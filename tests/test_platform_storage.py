import io
import os
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit
from uuid import uuid4

from botocore.response import StreamingBody
from flask import Flask

from api.routes.attachments import attachments
from services.oss_service import TemporaryReferenceStore, upload_asset_to_oss
from services.response_normalizer import NormalizedGeneratedAsset
from services.settings import get_app_settings


class PlatformTest(unittest.TestCase):
    def setUp(self):
        env = {
            "IMAGE_STORAGE_BACKEND": "s3",
            "S3_ENDPOINT": "https://s3.example.com",
            "S3_REGION": "region",
            "S3_BUCKET": "private",
            "S3_ACCESS_KEY_ID": "example",
            "S3_SECRET_ACCESS_KEY": "example",
            "REFERENCE_SIGNING_KEY": "test-signing-key",
            "IMAGE_PUBLIC_ORIGIN": "https://images.example.com",
            "OSS_BUCKET_FOLDER_PREFIX": "images",
            "OSS_TEMP_CUSTOM_DOMAIN": "https://legacy.example.com",
            "PROVIDER_TRUST_ENV": "true",
        }
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.settings = get_app_settings()
        self.s3 = MagicMock()
        self.s3.put_object.return_value = {"ETag": "etag", "ResponseMetadata": {}}
        self.enterContext(patch("services.s3_store.storage_client", return_value=self.s3))
        self.enterContext(patch("api.routes.attachments.storage_client", return_value=self.s3))
        app = Flask(__name__)
        app.register_blueprint(attachments)
        self.client = app.test_client()

    def test_settings_and_isolated_proxy(self):
        self.assertTrue(self.settings.http.provider.trust_env)
        self.assertFalse(self.settings.http.auth.trust_env)
        self.assertFalse(self.settings.http.notification.trust_env)
        self.assertFalse(self.settings.http.asset.trust_env)
        self.assertEqual(self.settings.oss.temporary_custom_domain, "")
        del os.environ["S3_SECRET_ACCESS_KEY"]
        with self.assertRaises(ValueError):
            get_app_settings()

    def test_signed_reference_cleanup(self):
        self.s3.generate_presigned_url.return_value = "https://s3.example.com/signed"
        store = TemporaryReferenceStore(self.settings)
        item = store.upload(b"image", "image/png", str(uuid4()))
        self.assertTrue(item.object_key.startswith("temp-references/"))
        path = urlsplit(item.signed_url).path
        self.assertTrue(item.signed_url.startswith("https://images.example.com/references/"))
        self.s3.head_object.return_value = {"ContentType": "image/png", "ContentLength": 5}
        self.assertEqual(self.client.head(path).status_code, 200)
        self.s3.head_object.assert_called_once_with(Bucket="private", Key=item.object_key)
        with patch("api.routes.attachments.time.time", return_value=int(path.split("/")[2])+1):
            self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get(path.replace(".png", ".jpg")).status_code, 404)
        self.assertEqual(self.client.get(path.replace(path.split("/")[3], "0"*64)).status_code, 404)
        self.s3.get_object.assert_not_called()
        self.assertEqual(store.delete_many([item]).deleted_count, 1)
        self.s3.delete_object.assert_called_once_with(Bucket="private", Key=item.object_key)

    def test_output_access(self):
        asset = NormalizedGeneratedAsset(
            asset_type="image_base64", mime_type="image/png", file_name="image.png",
            source_kind="bytes", payload=b"image",
        )
        result = upload_asset_to_oss(self.settings, asset)
        path = urlsplit(result.object_url).path
        self.assertRegex(path, r"^/attachments/[0-9a-f]{32}/[^/]+\.png$")
        self.assertEqual(result.object_key, "images/published/" + path.split("/", 2)[2])
        self.assertNotIn("ACL", self.s3.put_object.call_args.kwargs)
        attrs = {"ContentType": "image/png", "ContentLength": 5}
        self.s3.get_object.return_value = dict(attrs, Body=StreamingBody(io.BytesIO(b"image"), 5))
        self.s3.head_object.return_value = attrs
        with self.client.get(path) as r:
            self.assertEqual(r.data, b"image")
            self.assertEqual(r.content_type, "image/png")
        self.s3.get_object.assert_called_once_with(Bucket="private", Key=result.object_key)
        with self.client.head(path) as r:
            self.assertEqual(r.content_length, 5)
            self.assertEqual(r.data, b"")
        self.s3.head_object.assert_called_once_with(Bucket="private", Key=result.object_key)

    def test_private_names_inaccessible(self):
        for name in ("temp-references/a.png", "archive.png", "bad/a.png", "0"*32 + "/.."):
            self.assertEqual(self.client.get("/attachments/" + name).status_code, 404)
        self.s3.get_object.assert_not_called()

    def test_sweeper_skips_results_and_unexpired_references(self):
        from datetime import datetime, timedelta, timezone
        from services.cleanup_references import sweep
        now = datetime.now(timezone.utc)
        old = now - timedelta(days=2)
        key = f"temp-references/{uuid4().hex}/{uuid4().hex}.png"
        self.s3.get_paginator.return_value.paginate.return_value = [
            {"Contents": [
                {"Key": key, "LastModified": old},
                {"Key": key.replace(".png", ".jpg"), "LastModified": now},
                {"Key": "images/example.png", "LastModified": old},
                {"Key": "temp-references/other.png", "LastModified": old},
            ]}
        ]
        self.assertEqual(sweep(self.s3, self.settings.oss, now), 1)
        self.s3.delete_object.assert_called_once_with(Bucket="private", Key=key)
