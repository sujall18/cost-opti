"""AWS Lambda function to delete unused or orphaned EBS snapshots."""

import logging
import os
from typing import Set, Optional
import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)


class EBSSnapshotCleaner:
    """Manages cleanup of unused EBS snapshots in AWS."""

    def __init__(self, dry_run: bool = False, min_age_days: int = 0, excluded_tags: Optional[dict] = None):
        """
        Initialize the EBS Snapshot Cleaner.

        Args:
            dry_run: If True, only report what would be deleted without actually deleting.
            min_age_days: Minimum age in days before a snapshot can be deleted (default: 0).
            excluded_tags: Dictionary of tags to exclude from deletion (e.g., {'Backup': 'Important'}).
        """
        self.ec2 = boto3.client("ec2", region_name=os.getenv("AWS_REGION", "us-east-1"))
        self.dry_run = dry_run
        self.min_age_days = min_age_days
        self.excluded_tags = excluded_tags or {}
        self.snapshots_processed = 0
        self.snapshots_deleted = 0
        self.snapshots_skipped = 0

    def get_active_instance_ids(self) -> Set[str]:
        """
        Fetch all running EC2 instance IDs.

        Returns:
            Set of instance IDs that are currently running.
        """
        try:
            response = self.ec2.describe_instances(
                Filters=[{"Name": "instance-state-name", "Values": ["running"]}]
            )
            active_ids = set()
            for reservation in response["Reservations"]:
                for instance in reservation["Instances"]:
                    active_ids.add(instance["InstanceId"])
            logger.info(f"Found {len(active_ids)} active instances")
            return active_ids
        except ClientError as e:
            logger.error(f"Failed to fetch active instances: {e}")
            raise

    def is_snapshot_excluded(self, snapshot: dict) -> bool:
        """
        Check if a snapshot should be excluded from deletion based on tags.

        Args:
            snapshot: The snapshot object from AWS API.

        Returns:
            True if snapshot should be excluded, False otherwise.
        """
        tags = {tag["Key"]: tag["Value"] for tag in snapshot.get("Tags", [])}
        for key, value in self.excluded_tags.items():
            if tags.get(key) == value:
                logger.info(f"Skipping snapshot {snapshot['SnapshotId']} (excluded tag: {key}={value})")
                return True
        return False

    def is_snapshot_old_enough(self, snapshot: dict) -> bool:
        """
        Check if snapshot is old enough to be deleted based on min_age_days setting.

        Args:
            snapshot: The snapshot object from AWS API.

        Returns:
            True if snapshot age exceeds minimum threshold, False otherwise.
        """
        from datetime import datetime, timezone

        snapshot_time = snapshot["StartTime"].replace(tzinfo=None)
        current_time = datetime.utcnow()
        age_days = (current_time - snapshot_time).days

        if age_days < self.min_age_days:
            logger.info(
                f"Skipping snapshot {snapshot['SnapshotId']} (only {age_days} days old, min: {self.min_age_days})"
            )
            return False
        return True

    def should_delete_snapshot(self, snapshot: dict, active_instance_ids: Set[str]) -> bool:
        """
        Determine if a snapshot should be deleted based on volume attachment status.

        Args:
            snapshot: The snapshot object from AWS API.
            active_instance_ids: Set of currently running instance IDs.

        Returns:
            True if snapshot is orphaned/unused and should be deleted.
        """
        snapshot_id = snapshot["SnapshotId"]
        volume_id = snapshot.get("VolumeId")

        if not volume_id:
            logger.info(f"Snapshot {snapshot_id} has no associated volume (orphaned)")
            return True

        try:
            volume_response = self.ec2.describe_volumes(VolumeIds=[volume_id])
            attachments = volume_response["Volumes"][0]["Attachments"]

            if not attachments:
                logger.info(f"Snapshot {snapshot_id} volume has no attachments")
                return True

            for attachment in attachments:
                if attachment["InstanceId"] in active_instance_ids:
                    logger.info(f"Snapshot {snapshot_id} is attached to active instance {attachment['InstanceId']}")
                    return False

            logger.info(f"Snapshot {snapshot_id} volume is not attached to any active instance")
            return True

        except ClientError as e:
            if e.response["Error"]["Code"] == "InvalidVolume.NotFound":
                logger.info(f"Snapshot {snapshot_id} volume not found (deleted)")
                return True
            logger.error(f"Error checking snapshot {snapshot_id}: {e}")
            raise

    def cleanup_snapshots(self) -> dict:
        """
        Execute cleanup of unused EBS snapshots.

        Returns:
            Dictionary with statistics about the cleanup operation.
        """
        logger.info(f"Starting EBS snapshot cleanup (dry_run={self.dry_run})")

        try:
            # Fetch snapshots
            response = self.ec2.describe_snapshots(OwnerIds=["self"])
            snapshots = response["Snapshots"]
            logger.info(f"Found {len(snapshots)} total snapshots")

            # Get active instances
            active_instance_ids = self.get_active_instance_ids()

            # Process each snapshot
            for snapshot in snapshots:
                self.snapshots_processed += 1

                if self.is_snapshot_excluded(snapshot):
                    self.snapshots_skipped += 1
                    continue

                if not self.is_snapshot_old_enough(snapshot):
                    self.snapshots_skipped += 1
                    continue

                if self.should_delete_snapshot(snapshot, active_instance_ids):
                    self._delete_snapshot(snapshot["SnapshotId"])
                    self.snapshots_deleted += 1
                else:
                    self.snapshots_skipped += 1

        except ClientError as e:
            logger.error(f"Cleanup failed: {e}")
            raise

        return {
            "processed": self.snapshots_processed,
            "deleted": self.snapshots_deleted,
            "skipped": self.snapshots_skipped,
        }

    def _delete_snapshot(self, snapshot_id: str) -> None:
        """
        Delete a single snapshot.

        Args:
            snapshot_id: The ID of the snapshot to delete.
        """
        if self.dry_run:
            logger.info(f"[DRY-RUN] Would delete snapshot {snapshot_id}")
        else:
            try:
                self.ec2.delete_snapshot(SnapshotId=snapshot_id)
                logger.info(f"Deleted snapshot {snapshot_id}")
            except ClientError as e:
                logger.error(f"Failed to delete snapshot {snapshot_id}: {e}")
                raise


def lambda_handler(event: dict, context) -> dict:
    """
    AWS Lambda entry point for EBS snapshot cleanup.

    Args:
        event: Lambda event object (can contain configuration overrides).
        context: Lambda context object.

    Returns:
        Dictionary with cleanup statistics.
    """
    dry_run = os.getenv("DRY_RUN", "false").lower() == "true"
    min_age_days = int(os.getenv("MIN_AGE_DAYS", "0"))

    excluded_tags_str = os.getenv("EXCLUDED_TAGS", "")
    excluded_tags = {}
    if excluded_tags_str:
        # Format: "Key1=Value1,Key2=Value2"
        for pair in excluded_tags_str.split(","):
            key, value = pair.split("=")
            excluded_tags[key.strip()] = value.strip()

    cleaner = EBSSnapshotCleaner(
        dry_run=dry_run, min_age_days=min_age_days, excluded_tags=excluded_tags
    )
    stats = cleaner.cleanup_snapshots()

    logger.info(
        f"Cleanup complete - Processed: {stats['processed']}, "
        f"Deleted: {stats['deleted']}, Skipped: {stats['skipped']}"
    )

    return stats


if __name__ == "__main__":
    import sys

    dry_run = "--dry-run" in sys.argv
    min_age_days = 0
    excluded_tags = {}

    cleaner = EBSSnapshotCleaner(dry_run=dry_run, min_age_days=min_age_days)
    stats = cleaner.cleanup_snapshots()
    print(f"\nCleanup Results:\n  Processed: {stats['processed']}\n  Deleted: {stats['deleted']}\n  Skipped: {stats['skipped']}")
