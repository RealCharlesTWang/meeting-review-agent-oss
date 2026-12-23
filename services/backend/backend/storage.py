from collections.abc import Iterator
from contextlib import closing, contextmanager
from typing import BinaryIO, cast

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError


class UploadMissing(RuntimeError):
    """The uploaded recording has not been found in object storage."""


class UploadMismatch(RuntimeError):
    """Object metadata differs from the recording declaration."""


class StorageUnavailable(RuntimeError):
    """The object store could not complete the requested operation."""


class S3Storage:
    def __init__(
        self, endpoint_url: str, region: str, access_key: str, secret_key: str, bucket: str
    ) -> None:
        self._region = region
        self._bucket = bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint_url or None,
            region_name=region,
            aws_access_key_id=access_key or None,
            aws_secret_access_key=secret_key or None,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=5,
                read_timeout=30,
                retries={"mode": "standard", "total_max_attempts": 2},
                request_checksum_calculation="when_required",
            ),
        )

    def ensure_bucket(self) -> None:
        try:
            self._client.head_bucket(Bucket=self._bucket)
            return
        except ClientError as error:
            if error.response["Error"]["Code"] not in {"404", "NoSuchBucket", "NotFound"}:
                raise StorageUnavailable("Could not check the storage bucket") from error
        except BotoCoreError as error:
            raise StorageUnavailable("Could not check the storage bucket") from error

        options = {"Bucket": self._bucket}
        if self._region != "us-east-1":
            options["CreateBucketConfiguration"] = {"LocationConstraint": self._region}
        try:
            self._client.create_bucket(**options)
        except ClientError as error:
            if error.response["Error"]["Code"] != "BucketAlreadyOwnedByYou":
                raise StorageUnavailable("Could not create the storage bucket") from error
        except BotoCoreError as error:
            raise StorageUnavailable("Could not create the storage bucket") from error

    def presign_upload(
        self, object_key: str, content_type: str, size_bytes: int, expires_seconds: int
    ) -> tuple[str, dict[str, str]]:
        try:
            url = self._client.generate_presigned_url(
                "put_object",
                Params={
                    "Bucket": self._bucket,
                    "Key": object_key,
                    "ContentType": content_type,
                    "ContentLength": size_bytes,
                    "IfNoneMatch": "*",
                },
                ExpiresIn=expires_seconds,
            )
        except (BotoCoreError, ClientError) as error:
            raise StorageUnavailable("Could not prepare the recording upload") from error
        return url, {
            "Content-Type": content_type,
            "Content-Length": str(size_bytes),
            "If-None-Match": "*",
        }

    def presign_download(self, object_key: str, expires_seconds: int) -> str:
        try:
            return self._client.generate_presigned_url(
                "get_object",
                Params={
                    "Bucket": self._bucket,
                    "Key": object_key,
                    "ResponseCacheControl": "private, no-store",
                },
                ExpiresIn=expires_seconds,
            )
        except (BotoCoreError, ClientError) as error:
            raise StorageUnavailable("Could not prepare recording playback") from error

    def verify_upload(self, object_key: str, content_type: str, size_bytes: int) -> None:
        try:
            metadata = self._client.head_object(Bucket=self._bucket, Key=object_key)
        except ClientError as error:
            if error.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}:
                raise UploadMissing("Recording upload is missing") from error
            raise StorageUnavailable("Could not check the recording upload") from error
        except BotoCoreError as error:
            raise StorageUnavailable("Could not check the recording upload") from error
        if metadata["ContentLength"] != size_bytes or metadata.get("ContentType") != content_type:
            raise UploadMismatch("Uploaded recording size or media type differs from the declared value")

    def delete_audio(self, object_key: str) -> None:
        try:
            self._client.delete_object(Bucket=self._bucket, Key=object_key)
        except ClientError as error:
            if error.response["Error"]["Code"] != "NoSuchKey":
                raise StorageUnavailable("Could not delete the recording audio") from error
        except BotoCoreError as error:
            raise StorageUnavailable("Could not delete the recording audio") from error

    @contextmanager
    def open_audio(self, object_key: str) -> Iterator[BinaryIO]:
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=object_key)
            with closing(cast(BinaryIO, response["Body"])) as body:
                yield body
        except ClientError as error:
            if error.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}:
                raise UploadMissing("Recording upload is missing") from error
            raise StorageUnavailable("Could not read the recording upload") from error
        except BotoCoreError as error:
            raise StorageUnavailable("Could not read the recording upload") from error
