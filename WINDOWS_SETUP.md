# MediStock setup on Windows

This project uses Flask for the website, DynamoDB for account and inventory storage, and optionally SNS for low-stock email. The home page can load after setup, but login, registration, and inventory require the AWS resources described in `MediStock_Project_Guide.pdf`.

## 1. Install Python

Open PowerShell and run:

```powershell
winget install -e --id Python.Python.3.11
```

When installation finishes, close PowerShell and open a new window. Check that Python is available:

```powershell
py -3.11 --version
```

## 2. Extract and prepare the project

Keep `MediStock_Source.zip` in Downloads. In PowerShell, run:

```powershell
Expand-Archive -LiteralPath "$HOME\Downloads\MediStock_Source.zip" -DestinationPath "$HOME\Documents" -Force
Set-Location "$HOME\Documents\MediStock"
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

If you already extracted the ZIP, skip `Expand-Archive` and change to the extracted `MediStock` folder instead.

## 3. Configure AWS for local use

Before using login, registration or inventory, create the two DynamoDB tables in `us-east-1` as described in the project guide. Configure an AWS CLI profile with an identity that has permission to use those tables and, if testing alerts, the SNS topic:

```powershell
aws configure
```

Use temporary or otherwise approved credentials. Do not paste credentials into source files or commit them to GitHub. If AWS CLI is not installed, install it from the official AWS documentation first. The EC2 deployment in the project guide uses an IAM instance profile instead of local credentials.

## 4. Start the site locally

In the same PowerShell window, go to the project folder and run these commands one at a time:

```powershell
Set-Location "$HOME\Documents\MediStock"
$bytes = New-Object byte[] 48
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($bytes)
$env:SECRET_KEY = [Convert]::ToBase64String($bytes)
$env:AWS_REGION = "us-east-1"
$env:USERS_TABLE = "MediStock-Users"
$env:MEDICINES_TABLE = "MediStock-Medicines"
$env:SNS_TOPIC_ARN = ""
```

For low-stock email alerts, replace the empty SNS value with your real topic ARN. You can create an admin account from this terminal before starting the site:

```powershell
.\.venv\Scripts\python.exe -m flask --app app create-admin
```

Enter the admin details when prompted. Then start the website:

```powershell
.\.venv\Scripts\python.exe -m flask --app app run
```

Open `http://127.0.0.1:5000` in a browser. Leave PowerShell open while using the site. To stop it, focus PowerShell and press `Ctrl+C`. You can also register a staff account from the site. For the complete EC2 deployment, use the milestones in `MediStock_Project_Guide.pdf`.

## Safety

Use synthetic inventory examples only. Do not enter patient information or real credentials. This is an educational project, not a validated healthcare system.
