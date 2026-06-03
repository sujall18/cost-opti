"""Unit tests for EBS snapshot cleanup functionality."""

from unittest.mock import Mock, patch, MagicMock, call
import pytest
from datetime import datetime, timedelta
from ebs_cleanup import EBSSnapshotCleaner
from botocore.exceptions import ClientError


@patch('ebs_cleanup.boto3.client')
def test_dry_run_mode(mock_boto_client):
    """Test that dry-run mode doesn't actually delete snapshots."""
    mock_ec2 = MagicMock()
    mock_boto_client.return_value = mock_ec2
    mock_ec2.describe_snapshots.return_value = {
        'Snapshots': [
            {'SnapshotId': 'snap-123', 'VolumeId': None, 'StartTime': datetime.now(), 'Tags': []}
        ]
    }
    mock_ec2.describe_instances.return_value = {'Reservations': []}

    cleaner = EBSSnapshotCleaner(dry_run=True)
    stats = cleaner.cleanup_snapshots()

    assert stats['deleted'] == 1
    mock_ec2.delete_snapshot.assert_not_called()


@patch('ebs_cleanup.boto3.client')
def test_actual_deletion_in_non_dry_run(mock_boto_client):
    """Test that snapshots are actually deleted when dry_run=False."""
    mock_ec2 = MagicMock()
    mock_boto_client.return_value = mock_ec2
    mock_ec2.describe_snapshots.return_value = {
        'Snapshots': [
            {'SnapshotId': 'snap-123', 'VolumeId': None, 'StartTime': datetime.now(), 'Tags': []}
        ]
    }
    mock_ec2.describe_instances.return_value = {'Reservations': []}

    cleaner = EBSSnapshotCleaner(dry_run=False)
    stats = cleaner.cleanup_snapshots()

    assert stats['deleted'] == 1
    mock_ec2.delete_snapshot.assert_called_once_with(SnapshotId='snap-123')


def test_excluded_tags():
    """Test that snapshots with excluded tags are preserved."""
    cleaner = EBSSnapshotCleaner(excluded_tags={'Backup': 'Important'})

    snapshot = {
        'SnapshotId': 'snap-456',
        'VolumeId': None,
        'StartTime': datetime.now(),
        'Tags': [{'Key': 'Backup', 'Value': 'Important'}]
    }

    assert cleaner.is_snapshot_excluded(snapshot) is True


def test_non_excluded_tags():
    """Test that snapshots without excluded tags are not excluded."""
    cleaner = EBSSnapshotCleaner(excluded_tags={'Backup': 'Important'})

    snapshot = {
        'SnapshotId': 'snap-789',
        'VolumeId': None,
        'StartTime': datetime.now(),
        'Tags': [{'Key': 'Environment', 'Value': 'Test'}]
    }

    assert cleaner.is_snapshot_excluded(snapshot) is False


def test_no_tags_not_excluded():
    """Test that snapshots with no tags are not excluded."""
    cleaner = EBSSnapshotCleaner(excluded_tags={'Backup': 'Important'})

    snapshot = {
        'SnapshotId': 'snap-000',
        'VolumeId': None,
        'StartTime': datetime.now(),
        'Tags': []
    }

    assert cleaner.is_snapshot_excluded(snapshot) is False


@patch('ebs_cleanup.boto3.client')
def test_orphaned_snapshot_deletion(mock_boto_client):
    """Test that snapshots with no volume are marked for deletion."""
    mock_ec2 = MagicMock()
    mock_boto_client.return_value = mock_ec2

    cleaner = EBSSnapshotCleaner(dry_run=False)
    snapshot = {
        'SnapshotId': 'snap-orphaned',
        'VolumeId': None,
        'StartTime': datetime.now(),
        'Tags': []
    }

    assert cleaner.should_delete_snapshot(snapshot, set()) is True


@patch('ebs_cleanup.boto3.client')
def test_attached_snapshot_preservation(mock_boto_client):
    """Test that snapshots attached to active instances are preserved."""
    mock_ec2 = MagicMock()
    mock_boto_client.return_value = mock_ec2
    mock_ec2.describe_volumes.return_value = {
        'Volumes': [{'Attachments': [{'InstanceId': 'i-12345'}]}]
    }

    cleaner = EBSSnapshotCleaner(dry_run=False)
    snapshot = {'SnapshotId': 'snap-attached', 'VolumeId': 'vol-123', 'StartTime': datetime.now(), 'Tags': []}
    active_instances = {'i-12345'}

    assert cleaner.should_delete_snapshot(snapshot, active_instances) is False


@patch('ebs_cleanup.boto3.client')
def test_unattached_volume_snapshot(mock_boto_client):
    """Test that snapshots from unattached volumes are deleted."""
    mock_ec2 = MagicMock()
    mock_boto_client.return_value = mock_ec2
    mock_ec2.describe_volumes.return_value = {
        'Volumes': [{'Attachments': []}]
    }

    cleaner = EBSSnapshotCleaner(dry_run=False)
    snapshot = {'SnapshotId': 'snap-unattached', 'VolumeId': 'vol-456', 'StartTime': datetime.now(), 'Tags': []}

    assert cleaner.should_delete_snapshot(snapshot, set()) is True


@patch('ebs_cleanup.boto3.client')
def test_missing_volume_snapshot(mock_boto_client):
    """Test that snapshots with missing volumes are deleted."""
    mock_ec2 = MagicMock()
    mock_boto_client.return_value = mock_ec2

    error = ClientError(
        {'Error': {'Code': 'InvalidVolume.NotFound'}},
        'DescribeVolumes'
    )
    mock_ec2.describe_volumes.side_effect = error

    cleaner = EBSSnapshotCleaner(dry_run=False)
    snapshot = {'SnapshotId': 'snap-missing', 'VolumeId': 'vol-deleted', 'StartTime': datetime.now(), 'Tags': []}

    assert cleaner.should_delete_snapshot(snapshot, set()) is True


def test_min_age_days_young_snapshot():
    """Test that snapshots younger than min_age_days are preserved."""
    cleaner = EBSSnapshotCleaner(min_age_days=7)

    one_day_ago = datetime.utcnow() - timedelta(days=1)
    snapshot = {
        'SnapshotId': 'snap-young',
        'VolumeId': None,
        'StartTime': one_day_ago,
        'Tags': []
    }

    assert cleaner.is_snapshot_old_enough(snapshot) is False


def test_min_age_days_old_snapshot():
    """Test that snapshots older than min_age_days are eligible for deletion."""
    cleaner = EBSSnapshotCleaner(min_age_days=7)

    thirty_days_ago = datetime.utcnow() - timedelta(days=30)
    snapshot = {
        'SnapshotId': 'snap-old',
        'VolumeId': None,
        'StartTime': thirty_days_ago,
        'Tags': []
    }

    assert cleaner.is_snapshot_old_enough(snapshot) is True


@patch('ebs_cleanup.boto3.client')
def test_get_active_instance_ids(mock_boto_client):
    """Test that active instance IDs are correctly extracted."""
    mock_ec2 = MagicMock()
    mock_boto_client.return_value = mock_ec2
    mock_ec2.describe_instances.return_value = {
        'Reservations': [
            {
                'Instances': [
                    {'InstanceId': 'i-001'},
                    {'InstanceId': 'i-002'},
                ]
            },
            {
                'Instances': [
                    {'InstanceId': 'i-003'},
                ]
            }
        ]
    }

    cleaner = EBSSnapshotCleaner()
    active_ids = cleaner.get_active_instance_ids()

    assert active_ids == {'i-001', 'i-002', 'i-003'}


@patch('ebs_cleanup.boto3.client')
def test_statistics_initialization(mock_boto_client):
    """Test that statistics are properly initialized and tracked."""
    mock_ec2 = MagicMock()
    mock_boto_client.return_value = mock_ec2

    cleaner = EBSSnapshotCleaner()

    assert cleaner.snapshots_processed == 0
    assert cleaner.snapshots_deleted == 0
    assert cleaner.snapshots_skipped == 0


if __name__ == '__main__':
    pytest.main([__file__, '-v'])
