# MediStock — AWS-powered medical inventory management

A student learning project built with Python, Flask, HTML/CSS, Amazon EC2, Amazon DynamoDB, AWS IAM and Amazon SNS. It tracks medicine batches, quantities, expiry dates and low-stock thresholds.

> **Important:** This is an educational inventory demonstration, not a validated healthcare system. Use synthetic data only. Do not store patient information, clinical records or real credentials. Do not use it to make clinical or medicine-dispensing decisions.

## Features

- Staff registration and login; passwords are stored as Werkzeug password hashes.
- Admin accounts are created only from the server-side Flask CLI.
- Inventory create, read, update, delete and search.
- Batch number, category, quantity, threshold and ISO expiry date per batch.
- Dashboard counts for visible batches, low stock and expired batches.
- Separate Dashboard & Inventory, Low Stock and Expired views with a polished responsive layout.
- SNS publish when a batch first reaches/breaches its threshold. Replenishing above threshold resets the notification flag.
- CSRF protection, server-side validation, HTTP-only session cookies and role-aware sessions.

All signed-in users can manage inventory in this single-facility student version. Admin is a distinct role for identification and future extension; it is not a multi-facility/tenant design.

## Architecture and AWS resources

- EC2 runs Flask under Gunicorn and systemd.
- DynamoDB tables: `MediStock-Users` (partition key `email`, String) and `MediStock-Medicines` (partition key `medicine_id`, String).
- IAM instance profile gives the EC2 application access to only those tables and the SNS topic.
- SNS topic: `MediStock-LowStock`; subscribe an email address and confirm the subscription.
- Default Region: `us-east-1`. Keep all resources in the same Region.

No S3 or Lambda is required by the supplied project statement. GitHub is the source repository, not the hosting runtime.

## Prerequisites

Python 3.11+ for local development, Git, an AWS account, an email address for SNS testing, and a GitHub account. AWS may incur charges; review current pricing and delete lab resources after evidence collection.

## Local setup (optional)

For beginner-friendly Windows PowerShell steps, see [WINDOWS_SETUP.md](WINDOWS_SETUP.md). The app requires the two DynamoDB tables and AWS credentials for registration, login and inventory operations; the home page alone can load without connecting to those resources.

```bash
git clone YOUR_REPOSITORY_URL
cd MediStock
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows PowerShell: Copy-Item .env.example .env
```

Edit `.env` with a random secret and your real SNS topic ARN. Set AWS credentials using a supported local profile or environment variables; never commit credentials. Create the two DynamoDB tables and SNS topic first. For local development, `python-dotenv` is installed but the application intentionally does not auto-load `.env`; load it explicitly with `set -a; source .env; set +a` on Linux/macOS, or configure variables in your IDE/PowerShell.

```bash
flask --app app create-admin
flask --app app run
```

Open `http://127.0.0.1:5000`. Local testing uses your configured AWS identity. The built-in Flask server is not for production.

## EC2 deployment summary

1. Create the DynamoDB tables and SNS topic in `us-east-1`.
2. Create and confirm an email subscription on `MediStock-LowStock`.
3. Replace `ACCOUNT_ID` in `iam-policy-template.json`; attach the policy to an EC2 role with EC2 trust (`ec2.amazonaws.com`), then create an instance profile and attach it to EC2.
4. Launch Ubuntu 24.04 LTS EC2, small burstable instance appropriate for a lab, 12–20 GiB gp3 storage. Permit TCP 22 from your own public IP only. For this direct HTTP student lab, permit TCP 8000 from your own IP only. Production should use HTTPS via a reverse proxy/load balancer and secure cookies.
5. SSH in, install Python, Git and venv support. Create a dedicated service user and clone your GitHub repository into `/opt/medistock`.
6. Create `/etc/medistock/medistock.env` with `SECRET_KEY`, `AWS_REGION`, table names, SNS topic ARN, `COOKIE_SECURE=false` for the direct HTTP lab, and `LOG_LEVEL=INFO`. Set owner `root:medistock`, mode `640`. Do not copy `.env.example` unchanged.
7. Install dependencies in `/opt/medistock/.venv` and create the first admin. For the restricted direct-HTTP student lab only, change the supplied service bind address from loopback to `0.0.0.0:8000`, then install and start it:
   ```bash
   sudo sed -i 's/--bind 127.0.0.1:8000/--bind 0.0.0.0:8000/' /opt/medistock/medistock.service
   sudo cp /opt/medistock/medistock.service /etc/systemd/system/medistock.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now medistock
   ```
8. Verify `sudo systemctl status medistock` and `sudo journalctl -u medistock -n 100 --no-pager`. Browse to `http://EC2_PUBLIC_IPV4:8000`. This direct bind is suitable only while the security group restricts TCP 8000 to your own IP; production requires HTTPS/reverse proxy.
9. Update with `git pull` followed by `sudo systemctl restart medistock`.

The complete step-by-step deployment instructions, IAM setup, test matrix and cleanup procedure are in `MediStock_Project_Guide.pdf`.

## Database design

### MediStock-Users
- Partition key: `email` (String).
- Attributes: `name` (String), `password_hash` (String), `role` (`admin` or `staff`), `created_at` (ISO-8601 String).
- Access pattern: strongly consistent `GetItem` by email; conditional `PutItem` prevents duplicate registration.

### MediStock-Medicines
- Partition key: `medicine_id` (String UUID).
- Attributes: `name`, `category`, `batch_number`, `expiry_date`, `created_by`, `created_at`, `updated_at` (Strings); `quantity`, `threshold` (Numbers); `low_stock_notified` (Boolean).
- Access patterns: `GetItem`/`PutItem`/`DeleteItem` by medicine_id; paginated `Scan` for small student-lab inventory and in-app search. Scan reads the table and is not a scalable search design; add a GSI or dedicated search service only for a larger future version.

## IAM permissions

Use `iam-policy-template.json` and replace `ACCOUNT_ID` with your 12-digit AWS account ID. The EC2 role trust policy must allow `ec2.amazonaws.com` to call `sts:AssumeRole`. Attach the role to an instance profile and the profile to EC2. Do not put access keys on the instance. The app needs:
- DynamoDB: `GetItem`, `PutItem`, `UpdateItem`, `DeleteItem`, `Scan` on the two named tables.
- SNS: `Publish` on the single topic ARN.

The application does not create tables or subscriptions; create them in the console as described in the PDF.

## SNS delivery behavior

SNS `Publish` acceptance is not proof that an email arrived. The recipient must confirm the email subscription first. Check SNS subscription status and delivery status/CloudWatch metrics if available. The app sends only medicine/batch/quantity/threshold metadata, never account passwords. A publish accepted by SNS but followed by an app-side failure before the notification flag update can result in a duplicate alert on a later edit; this is an at-least-once lab notification pattern.

## Security and limitations

- Public registration can create staff only. Create admin with `flask --app app create-admin` on the server.
- CSRF protection is enabled for forms. Passwords are hashed. Sessions are HTTP-only and SameSite=Lax.
- `COOKIE_SECURE=false` is required for the direct HTTP lab. Set it to `true` only after HTTPS is configured.
- There is no rate limiting, MFA, audit trail, multi-facility data isolation, automated backup, or production-grade high availability. Do not expose the HTTP lab port publicly.
- All logged-in users in this single-facility version can add/edit/delete inventory. Admin/staff distinction is stored and shown but not used to restrict inventory actions.
- DynamoDB Scan is suitable only for a small lab dataset; each scan page is limited to 1 MB and the application paginates.
- SNS email fan-out is configured by AWS, not by this app. Email subscription confirmation is mandatory.

## Testing

Use synthetic examples only:
- Register a staff user; login/logout; try a wrong password.
- Add a medicine with quantity 100, threshold 20; verify it appears.
- Edit quantity to 10; verify low-stock status and (if SNS subscription confirmed) an email alert.
- Increase quantity above threshold; lower it again to verify a new alert can be published.
- Search by name, category and batch; edit and delete a record.
- Try invalid quantities, malformed batch numbers, duplicate registration and unauthenticated dashboard access.
- Verify AWS denial behavior by inspecting logs, then restore the correct IAM permissions.

## Troubleshooting

- `RuntimeError` about SECRET_KEY: configure a random secret at least 32 characters long.
- `AccessDeniedException`: confirm EC2 instance profile, role policy resource ARNs, table/topic Region and role attachment.
- `ResourceNotFoundException`: table/topic name or Region does not match the environment file.
- No email: confirm SNS subscription, check that it is `Confirmed`, verify topic ARN/Region and `sns:Publish`.
- Port unreachable: verify EC2 status checks, public IPv4, route to an internet gateway, and inbound TCP 8000 from your current IP.
- Service exits: inspect `sudo journalctl -u medistock -n 100 --no-pager`; confirm environment file permissions and dependency installation.
- After changing code: `git pull` and `sudo systemctl restart medistock`.

## Official documentation

- [EC2 IAM roles](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/iam-roles-for-amazon-ec2.html)
- [DynamoDB with Python/Boto3](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/programming-with-python.html)
- [DynamoDB Scan and pagination](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/Scan.html)
- [SNS email subscriptions](https://docs.aws.amazon.com/sns/latest/dg/sns-email-notifications.html)
- [SNS publishing](https://docs.aws.amazon.com/sns/latest/dg/sns-publishing.html)
- [Flask deployment](https://flask.palletsprojects.com/en/stable/deploying/)
- [Gunicorn documentation](https://docs.gunicorn.org/en/stable/)

## Cleanup

After saving screenshots and any required synthetic evidence: stop/delete the EC2 instance; detach and delete only the MediStock instance profile/role/policy; delete only `MediStock-Users`, `MediStock-Medicines`, and `MediStock-LowStock` after confirming no required data remains. Remove the SNS subscription and key pair if created only for this lab. Do not delete shared VPCs, route tables, security groups, IAM roles, or resources used by other projects.
