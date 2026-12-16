import os
import re
import uuid
import logging
from datetime import date, datetime, timezone
from functools import wraps

import boto3
from botocore.exceptions import ClientError, BotoCoreError
from flask import Flask, render_template, request, redirect, url_for, flash, session, abort
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import generate_password_hash, check_password_hash
import click

# MediStock is a single-facility student project. Do not store patient records here.
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("medistock")

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY", ""),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "false").lower() == "true",
    PERMANENT_SESSION_LIFETIME=60 * 60 * 8,
)
if len(app.config["SECRET_KEY"]) < 32:
    raise RuntimeError("Set SECRET_KEY to a random value of at least 32 characters.")
CSRFProtect(app)

REGION = os.getenv("AWS_REGION", "us-east-1")
USERS_TABLE_NAME = os.getenv("USERS_TABLE", "MediStock-Users")
MEDICINES_TABLE_NAME = os.getenv("MEDICINES_TABLE", "MediStock-Medicines")
SNS_TOPIC_ARN = os.getenv("SNS_TOPIC_ARN", "").strip()

dynamodb = boto3.resource("dynamodb", region_name=REGION)
users_table = dynamodb.Table(USERS_TABLE_NAME)
medicines_table = dynamodb.Table(MEDICINES_TABLE_NAME)
sns = boto3.client("sns", region_name=REGION)


def aws_error(exc, action):
    code = getattr(exc, "response", {}).get("Error", {}).get("Code", "AWS_ERROR")
    logger.error("AWS operation %s failed (%s)", action, code)
    flash(f"AWS could not complete {action}. Check the EC2 IAM role, Region, and resource names. ({code})", "error")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_email"):
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_email"):
            return redirect(url_for("login"))
        if session.get("role") != "admin":
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def get_inventory():
    """Read every inventory page; DynamoDB Scan responses are limited to 1 MB."""
    paginator = medicines_table.meta.client.get_paginator("scan")
    items = []
    for page in paginator.paginate(TableName=MEDICINES_TABLE_NAME):
        items.extend(page.get("Items", []))
    return sorted(items, key=lambda item: (item.get("name", "").lower(), item.get("batch_number", "")))


def send_low_stock_alert(item):
    """Publish only medicine/batch/quantity metadata; never publish user credentials."""
    if not SNS_TOPIC_ARN:
        logger.warning("SNS_TOPIC_ARN is not configured; low-stock email was not sent.")
        return False
    message = (
        f"Low stock alert for {item['name']}.\n"
        f"Batch: {item['batch_number']}\n"
        f"Current quantity: {item['quantity']}\n"
        f"Configured threshold: {item['threshold']}\n"
        "Please review the inventory in MediStock."
    )
    sns.publish(
        TopicArn=SNS_TOPIC_ARN,
        Subject="MediStock low-stock alert",
        Message=message,
    )
    return True


def notify_if_needed(item, previous_notified=False):
    if item["quantity"] <= item["threshold"] and not previous_notified:
        try:
            send_low_stock_alert(item)
            # Mark only after SNS accepts the publish request. SNS email delivery still
            # depends on a confirmed subscription and downstream delivery.
            if SNS_TOPIC_ARN:
                medicines_table.update_item(
                    Key={"medicine_id": item["medicine_id"]},
                    UpdateExpression="SET low_stock_notified = :yes",
                    ExpressionAttributeValues={":yes": True},
                )
        except (ClientError, BotoCoreError) as exc:
            logger.exception("Low-stock notification failed")
            flash("Medicine saved, but the low-stock notification could not be published. Check SNS permissions.", "warning")


def validate_medicine(form):
    name = form.get("name", "").strip()
    category = form.get("category", "").strip()
    batch = form.get("batch_number", "").strip()
    expiry = form.get("expiry_date", "").strip()
    try:
        quantity = int(form.get("quantity", ""))
        threshold = int(form.get("threshold", ""))
    except (TypeError, ValueError):
        raise ValueError("Quantity and threshold must be whole numbers.")
    if not name or len(name) > 100:
        raise ValueError("Medicine name is required and must be 100 characters or fewer.")
    if not category or len(category) > 60:
        raise ValueError("Category is required and must be 60 characters or fewer.")
    if not batch or len(batch) > 60 or not re.fullmatch(r"[A-Za-z0-9._/-]+", batch):
        raise ValueError("Enter a valid batch number (letters, numbers, dot, underscore, slash or hyphen).")
    try:
        date.fromisoformat(expiry)
    except ValueError:
        raise ValueError("Enter a valid expiry date.")
    if quantity < 0 or quantity > 10000000 or threshold < 0 or threshold > 10000000:
        raise ValueError("Quantity and threshold must be between 0 and 10,000,000.")
    return {
        "name": name, "category": category, "batch_number": batch,
        "expiry_date": expiry, "quantity": quantity, "threshold": threshold,
    }


@app.context_processor
def inject_now():
    return {"today_iso": date.today().isoformat()}


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or len(name) > 80 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            flash("Enter a valid name and email address.", "error")
        elif len(password) < 10:
            flash("Password must contain at least 10 characters.", "error")
        else:
            try:
                users_table.put_item(
                    Item={
                        "email": email,
                        "name": name,
                        "password_hash": generate_password_hash(password),
                        "role": "staff",
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    },
                    ConditionExpression="attribute_not_exists(email)",
                )
                flash("Registration successful. You can now log in.", "success")
                return redirect(url_for("login"))
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                    flash("An account with that email already exists.", "error")
                else:
                    aws_error(exc, "account registration")
            except (BotoCoreError, Exception) as exc:
                logger.exception("Registration failed: %s", type(exc).__name__)
                flash("Registration failed. Check AWS connectivity and try again.", "error")
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        try:
            result = users_table.get_item(Key={"email": email}, ConsistentRead=True)
            user = result.get("Item")
            if user and check_password_hash(user.get("password_hash", ""), password):
                session.clear()
                session["user_email"] = user["email"]
                session["user_name"] = user["name"]
                session["role"] = user.get("role", "staff")
                session.permanent = True
                flash(f"Welcome, {user['name']}!", "success")
                return redirect(url_for("dashboard"))
            flash("Email or password is incorrect.", "error")
        except (ClientError, BotoCoreError) as exc:
            aws_error(exc, "login")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("index"))


@app.route("/dashboard")
@login_required
def dashboard():
    try:
        all_medicines = get_inventory()
        today = date.today().isoformat()
        low_stock_count = sum(1 for m in all_medicines if int(m.get("quantity", 0)) <= int(m.get("threshold", 0)))
        expired_count = sum(1 for m in all_medicines if m.get("expiry_date", "") < today)
        view = request.args.get("view", "all")
        medicines = all_medicines
        if view == "low":
            medicines = [m for m in medicines if int(m.get("quantity", 0)) <= int(m.get("threshold", 0))]
        elif view == "expired":
            medicines = [m for m in medicines if m.get("expiry_date", "") < today]
        else:
            view = "all"
        query = request.args.get("q", "").strip().lower()
        if query:
            medicines = [m for m in medicines if query in m.get("name", "").lower()
                         or query in m.get("batch_number", "").lower()
                         or query in m.get("category", "").lower()]
        return render_template(
            "dashboard.html", medicines=medicines, low_stock_count=low_stock_count,
            expired_count=expired_count, total_count=len(all_medicines), query=query, view=view,
        )
    except (ClientError, BotoCoreError) as exc:
        aws_error(exc, "load inventory")
        return render_template("dashboard.html", medicines=[], low_stock_count=0,
                               expired_count=0, total_count=0, query="")


@app.route("/medicine/new", methods=["GET", "POST"])
@login_required
def add_medicine():
    if request.method == "POST":
        try:
            data = validate_medicine(request.form)
            data.update({
                "medicine_id": str(uuid.uuid4()),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "created_by": session["user_email"],
                "low_stock_notified": False,
            })
            medicines_table.put_item(Item=data, ConditionExpression="attribute_not_exists(medicine_id)")
            notify_if_needed(data)
            flash("Medicine batch added successfully.", "success")
            return redirect(url_for("dashboard"))
        except ValueError as exc:
            flash(str(exc), "error")
        except (ClientError, BotoCoreError) as exc:
            aws_error(exc, "add medicine")
    return render_template("medicine_form.html", medicine=None, page_title="Add medicine")


@app.route("/medicine/<medicine_id>/edit", methods=["GET", "POST"])
@login_required
def edit_medicine(medicine_id):
    try:
        result = medicines_table.get_item(Key={"medicine_id": medicine_id}, ConsistentRead=True)
        medicine = result.get("Item")
        if not medicine:
            abort(404)
        if request.method == "POST":
            data = validate_medicine(request.form)
            previous_notified = bool(medicine.get("low_stock_notified", False))
            data.update({
                "medicine_id": medicine_id,
                "created_at": medicine.get("created_at", ""),
                "created_by": medicine.get("created_by", ""),
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "low_stock_notified": previous_notified if data["quantity"] <= data["threshold"] else False,
            })
            medicines_table.put_item(Item=data)
            notify_if_needed(data, previous_notified=previous_notified)
            flash("Medicine batch updated.", "success")
            return redirect(url_for("dashboard"))
        return render_template("medicine_form.html", medicine=medicine, page_title="Edit medicine")
    except ValueError as exc:
        flash(str(exc), "error")
        return render_template("medicine_form.html", medicine=None, page_title="Edit medicine"), 400
    except (ClientError, BotoCoreError) as exc:
        aws_error(exc, "edit medicine")
        return redirect(url_for("dashboard"))


@app.route("/medicine/<medicine_id>/delete", methods=["POST"])
@login_required
def delete_medicine(medicine_id):
    try:
        medicines_table.delete_item(
            Key={"medicine_id": medicine_id},
            ConditionExpression="attribute_exists(medicine_id)",
        )
        flash("Medicine batch deleted.", "success")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            flash("That medicine batch no longer exists.", "warning")
        else:
            aws_error(exc, "delete medicine")
    except BotoCoreError as exc:
        aws_error(exc, "delete medicine")
    return redirect(url_for("dashboard"))


@app.cli.command("create-admin")
@click.option("--name", prompt="Admin display name")
@click.option("--email", prompt="Admin email")
@click.password_option()
def create_admin(name, email, password):
    """Create the first admin from the server terminal; never expose this as a public route."""
    email = email.strip().lower()
    if not name.strip() or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(password) < 10:
        raise click.ClickException("Provide a name, valid email, and password of at least 10 characters.")
    try:
        users_table.put_item(
            Item={
                "email": email, "name": name.strip(),
                "password_hash": generate_password_hash(password), "role": "admin",
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
            ConditionExpression="attribute_not_exists(email)",
        )
        click.echo(f"Admin account created for {email}")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise click.ClickException("That email already has an account.")
        raise click.ClickException("AWS rejected the request. Check IAM permissions and table configuration.")


@app.errorhandler(403)
def forbidden(_error):
    return render_template("error.html", code=403, message="You do not have permission to access this page."), 403


@app.errorhandler(404)
def not_found(_error):
    return render_template("error.html", code=404, message="The requested page or medicine batch was not found."), 404


@app.errorhandler(500)
def server_error(_error):
    logger.exception("Unhandled server error")
    return render_template("error.html", code=500, message="An unexpected error occurred. Check the server logs."), 500


if __name__ == "__main__":
    # Local lab only. Use Gunicorn + systemd on EC2.
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")), debug=False)
