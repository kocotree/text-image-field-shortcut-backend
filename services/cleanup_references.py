"""Sweep only abandoned, expired temporary objects from this application's bucket."""
from datetime import datetime, timedelta, timezone
import re
import time

from services.s3_store import storage_client
from services.settings import get_app_settings


def sweep(client, settings, now):
    prefix = settings.temporary_reference_prefix + "/"
    if settings.backend != "s3" or prefix != "temp-references/":
        raise ValueError("Refusing unrecognized cleanup scope")
    cutoff = now - timedelta(seconds=max(86400, settings.temporary_url_ttl_seconds))
    removed = 0
    for page in client.get_paginator("list_objects_v2").paginate(
        Bucket=settings.bucket_name, Prefix=prefix
    ):
        for item in page.get("Contents", []):
            if item["LastModified"] >= cutoff:
                continue
            if not re.fullmatch(r"temp-references/[0-9a-f]{32}/[0-9a-f]{32}\.[a-z0-9]{1,9}", item["Key"]):
                continue
            client.delete_object(Bucket=settings.bucket_name, Key=item["Key"])
            removed += 1
    return removed


if __name__ == "__main__":
    settings = get_app_settings().oss
    s3 = storage_client(settings.endpoint, settings.region)
    while True:
        try:
            count = sweep(s3, settings, datetime.now(timezone.utc))
            print("Expired references removed:", count, flush=True)
        except Exception as error:
            print("Reference cleanup failed:", type(error).__name__, flush=True)
        time.sleep(6 * 3600)
