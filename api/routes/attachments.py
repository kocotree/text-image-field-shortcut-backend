"""Serve durable, non-enumerable output URLs without making the bucket public."""
import re
import hmac
import time

from botocore.exceptions import ClientError
from flask import Flask, Blueprint, Response, abort, request

from services.s3_store import storage_client, reference_signature
from services.settings import get_app_settings

attachments = Blueprint("attachments", __name__)


@attachments.get("/attachments/<token>/<name>")
def attachment(token: str, name: str):
    settings = get_app_settings().oss
    if (
        settings.backend != "s3"
        or not re.fullmatch("[0-9a-f]{32}", token)
        or name in (".", "..")
        or "\\" in name
    ):
        abort(404)
    return _serve(settings, f"{settings.bucket_prefix}/published/{token}/{name}")


@attachments.get("/references/<int:deadline>/<signature>/<batch>/<name>")
def reference(deadline: int, signature: str, batch: str, name: str):
    settings = get_app_settings().oss
    now = int(time.time())
    if (
        settings.backend != "s3"
        or not now < deadline <= now + settings.temporary_url_ttl_seconds
        or not re.fullmatch("[0-9a-f]{64}", signature)
        or not re.fullmatch("[0-9a-f]{32}", batch)
        or not re.fullmatch(r"[0-9a-f]{32}\.[a-z0-9]{1,9}", name)
    ):
        abort(404)
    key = f"{settings.temporary_reference_prefix}/{batch}/{name}"
    if not hmac.compare_digest(signature, reference_signature(key, deadline)):
        abort(404)
    return _serve(settings, key)


def _serve(settings, key: str):
    client = storage_client(settings.endpoint, settings.region)
    head = request.method == "HEAD"
    try:
        fetch = client.head_object if head else client.get_object
        stored = fetch(Bucket=settings.bucket_name, Key=key)
    except ClientError as exc:
        if exc.response["ResponseMetadata"]["HTTPStatusCode"] in (403, 404):
            abort(404)
        raise
    response = Response(content_type=stored["ContentType"])
    if not head:
        body = stored["Body"]
        response.response = body.iter_chunks(chunk_size=128 * 1024)
        response.call_on_close(body.close)
    response.content_length = stored["ContentLength"]
    response.headers["Content-Disposition"] = "inline"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response.headers["Cache-Control"] = "private, no-store"
    return response


# A separate worker pool avoids deadlocks when all generation threads
# are waiting for the provider to fetch a reference simultaneously.
app = Flask(__name__)
app.register_blueprint(attachments)


@app.get("/health")
def health():
    get_app_settings()
    return {"status": "healthy"}
