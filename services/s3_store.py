"""Private S3-compatible storage, with per-object URLs for field attachments."""
from dataclasses import dataclass
from datetime import timedelta
from functools import lru_cache
import os
import hmac
import time
from urllib.parse import quote
from uuid import uuid4

import boto3
from botocore.config import Config

from services.settings import OssSettings


@lru_cache(maxsize=4)
def storage_client(endpoint: str, region: str):
    return boto3.client(
        "s3",
        endpoint_url=f"https://{endpoint}",
        region_name=region,
        aws_access_key_id=os.environ["S3_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["S3_SECRET_ACCESS_KEY"],
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "virtual"},
            proxies={},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            connect_timeout=10,
            read_timeout=120,
            max_pool_connections=24,
        ),
    )


@dataclass(frozen=True)
class WriteResult:
    etag: str
    request_id: str


@dataclass(frozen=True)
class SignedUrl:
    url: str


class S3Store:
    """Adapt the three operations used by the existing OSS pipeline."""

    def __init__(self, settings: OssSettings):
        self.settings = settings
        self.client = storage_client(settings.endpoint, settings.region)

    def put_object(self, request):
        # Objects stay private, including those fetched by Feishu.
        result = self.client.put_object(
            Bucket=request.bucket, Key=request.key,
            Body=request.body, ContentType=request.content_type,
        )
        return WriteResult(
            result["ETag"], result["ResponseMetadata"].get("RequestId", "")
        )

    def presign(self, request, *, expires: timedelta):
        # The S3 hostname can resolve to a carrier-grade NAT address from
        # provider networks. Give providers a short-lived, public HTTPS URL.
        deadline = int(time.time() + expires.total_seconds())
        prefix = self.settings.temporary_reference_prefix + "/"
        if not request.key.startswith(prefix):
            raise ValueError("Only staged references may receive signed URLs")
        signature = reference_signature(request.key, deadline)
        suffix = request.key.removeprefix(prefix)
        return SignedUrl(
            f"{self.settings.public_origin}/references/{deadline}/{signature}/{suffix}"
        )

    def delete_object(self, request):
        self.client.delete_object(Bucket=request.bucket, Key=request.key)


def published_asset(settings: OssSettings, file_name: str) -> tuple[str, str]:
    # Feishu may fetch an attachment long after completion. Only new outputs
    # get a random capability, never the migrated archive or reference images.
    path = f"{uuid4().hex}/{file_name}"
    return (
        f"{settings.bucket_prefix}/published/{path}",
        f"{settings.public_origin}/attachments/{quote(path)}",
    )


def reference_signature(key: str, deadline: int) -> str:
    return hmac.digest(
        os.environ["REFERENCE_SIGNING_KEY"].encode(),
        f"GET\n{deadline}\n{key}".encode(),
        "sha256",
    ).hex()
