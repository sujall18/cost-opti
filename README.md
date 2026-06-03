# cost-opti: AWS EBS Snapshot Cost Optimizer

Automatically identify and safely delete unused EBS snapshots to reduce AWS storage costs.

## Overview

EBS snapshots are a critical backup mechanism, but they accumulate over time—especially after instance or volume termination. This tool helps you reclaim wasted storage costs by identifying orphaned snapshots that are no longer needed.

### Key Features

✅ **Safety First** - Dry-run mode lets you preview deletions before execution  
✅ **Smart Filtering** - Exclude snapshots by tags and age thresholds  
✅ **Comprehensive Logging** - Full audit trail of all operations  
✅ **AWS-Native** - Deploys as AWS Lambda for cost-effective, scheduled cleanup  
✅ **Fully Tested** - Unit tests with AWS service mocking (moto)

## How It Works

The cleanup process follows these steps:

1. **Fetch all snapshots** owned by your AWS account
2. **Validate each snapshot** against active resources:
   - If snapshot has no associated volume → marked for deletion
   - If volume exists but has no attachments → marked for deletion
   - If volume is attached only to stopped/terminated instances → marked for deletion
   - If volume is attached to a running instance → preserved
3. **Apply safety filters**:
   - Respect minimum age threshold (don't delete recent snapshots)
   - Honor exclusion tags (e.g., `Backup=Important`)
4. **Execute or preview** (dry-run mode)

## Installation

### Prerequisites

- Python 3.8+
- AWS account with appropriate IAM permissions
- boto3 library

### Setup

```bash
git clone https://github.com/sujall18/cost-opti.git
cd cost-opti
pip install -r requirements.txt
```

## Usage

### Local Testing (Dry-Run)

```bash
export DRY_RUN=true
export MIN_AGE_DAYS=7
python ebs_cleanup.py --dry-run
```

### Lambda Deployment

1. **Create Lambda Function**
   ```bash
   aws lambda create-function \
     --function-name ebs-snapshot-cleanup \
     --runtime python3.11 \
     --role arn:aws:iam::YOUR_ACCOUNT:role/lambda-execution-role \
     --handler ebs_cleanup.lambda_handler \
     --zip-file fileb://deployment.zip
   ```

2. **Set Environment Variables**
   ```bash
   aws lambda update-function-configuration \
     --function-name ebs-snapshot-cleanup \
     --environment Variables={DRY_RUN=false,MIN_AGE_DAYS=7,EXCLUDED_TAGS="Backup=Important,Archive=Keep"}
   ```

3. **Create EventBridge Schedule** (run daily)
   ```bash
   aws events put-rule \
     --name ebs-cleanup-daily \
     --schedule-expression "cron(0 2 * * ? *)"
   ```

## Configuration

Configure the cleanup behavior using environment variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `DRY_RUN` | `false` | If `true`, only report deletions without executing |
| `MIN_AGE_DAYS` | `0` | Minimum age in days before snapshot can be deleted |
| `EXCLUDED_TAGS` | `` | Tags to exclude from deletion (format: `Key1=Value1,Key2=Value2`) |

### Example Configurations

**Safe defaults (7-day grace period, preserve tagged backups)**
```bash
DRY_RUN=false
MIN_AGE_DAYS=7
EXCLUDED_TAGS="Backup=Important,Archive=Keep"
```

**Aggressive cleanup (immediate deletion, no exclusions)**
```bash
DRY_RUN=false
MIN_AGE_DAYS=0
EXCLUDED_TAGS=""
```

## AWS IAM Permissions

Attach this policy to the Lambda execution role:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "ec2:DescribeSnapshots",
        "ec2:DescribeVolumes",
        "ec2:DescribeInstances",
        "ec2:DeleteSnapshot"
      ],
      "Resource": "*"
    }
  ]
}
```

## Cost Impact

### Typical Savings Estimate

- **Average snapshot storage cost**: $0.05 per GB-month
- **Typical unused snapshots**: 10-30% of total
- **Example scenario**: 100 GB of orphaned snapshots = **$5/month** ($60/year)

For organizations with thousands of snapshots, savings can reach **$500-2000+ per month**.

## Testing

Run the test suite locally:

```bash
pip install pytest moto
pytest test_ebs_cleanup.py -v
```

### Test Coverage

- ✅ Orphaned snapshot deletion
- ✅ Dry-run mode functionality
- ✅ Attached snapshot preservation
- ✅ Minimum age filtering
- ✅ Tag-based exclusion
- ✅ Statistics tracking

## Architecture

```
┌─────────────────┐
│  EventBridge    │ (Scheduled trigger)
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│  Lambda Function│
│  ebs_cleanup.py │
└────────┬────────┘
         │
    ┌────▼────────────┐
    │                 │
    ▼                 ▼
AWS EC2 API    CloudWatch Logs
(describe,    (audit trail)
 delete)
```

## Logging & Monitoring

All operations are logged to CloudWatch with levels:

- **INFO**: Snapshots processed, deletions executed
- **WARNING**: Skipped snapshots (too new, excluded)
- **ERROR**: AWS API failures, permission issues

Monitor your cleanup runs:

```bash
aws logs tail /aws/lambda/ebs-snapshot-cleanup --follow
```

## Safety Considerations

⚠️ **Important**:

1. **Always test with `DRY_RUN=true` first**
2. **Start with high `MIN_AGE_DAYS` values** (e.g., 30 days)
3. **Use `EXCLUDED_TAGS`** for snapshots you must keep
4. **Review CloudWatch logs** before automated execution
5. **Monitor cost impact** to verify savings

## Troubleshooting

### "InvalidVolume.NotFound" Errors
Normal behavior - snapshot's source volume was deleted. The snapshot will be cleaned up.

### No Snapshots Deleted
Check:
- `MIN_AGE_DAYS` threshold (snapshots may be too new)
- `EXCLUDED_TAGS` configuration (all snapshots may be tagged)
- IAM permissions (missing `ec2:DeleteSnapshot`)

### Permission Denied
Ensure Lambda execution role has the IAM policy above.

## Development

### Adding Features

1. Update `EBSSnapshotCleaner` class in `ebs_cleanup.py`
2. Add corresponding tests in `test_ebs_cleanup.py`
3. Run test suite: `pytest test_ebs_cleanup.py -v`

### Code Style

- Type hints required for all functions
- Docstrings for all public methods
- Follow PEP 8 (checked via linting)

## Contributing

Contributions welcome! Please:
1. Add tests for new features
2. Run full test suite before submitting
3. Update README with usage examples

## License

MIT License - see LICENSE file for details

## Support

Found an issue? Have questions?
- Open an issue on [GitHub](https://github.com/sujall18/cost-opti/issues)
- Check CloudWatch logs for detailed error messages

---

**Made for AWS cost optimization. Tested. Production-ready.**
