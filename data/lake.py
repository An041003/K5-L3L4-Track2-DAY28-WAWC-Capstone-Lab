"""Delta tables and JSON objects in the lake bucket, managed by one pipeline writer."""
import json
import os
from functools import cached_property

import boto3
from botocore.exceptions import ClientError
from deltalake import DeltaTable, write_deltalake
from deltalake.exceptions import TableNotFoundError


class Lake:
    @cached_property
    def options(self):
        return dict(AWS_ENDPOINT_URL=os.environ["S3_ENDPOINT"], AWS_REGION="us-east-1",
                    AWS_ACCESS_KEY_ID=os.environ["MINIO_ROOT_USER"],
                    AWS_SECRET_ACCESS_KEY=os.environ["MINIO_ROOT_PASSWORD"],
                    AWS_ALLOW_HTTP="true", AWS_S3_ALLOW_UNSAFE_RENAME="true")

    @cached_property
    def s3(self):
        return boto3.client("s3", endpoint_url=self.options["AWS_ENDPOINT_URL"], region_name="us-east-1",
                            aws_access_key_id=self.options["AWS_ACCESS_KEY_ID"],
                            aws_secret_access_key=self.options["AWS_SECRET_ACCESS_KEY"])

    def bootstrap(self):
        for bucket in ("lake", "artifacts", "langfuse"):
            try:
                self.s3.create_bucket(Bucket=bucket)
            except ClientError as e:
                if e.response["Error"]["Code"] != "BucketAlreadyOwnedByYou":
                    raise

    def table(self, name, version=None):
        return DeltaTable(f"s3://lake/{name}", version=version, storage_options=self.options)

    def version(self, name):
        try:
            return self.table(name).version()
        except TableNotFoundError:
            return -1

    def read(self, name, version=None):
        return self.table(name, version).to_pyarrow_table()

    def write(self, name, table, mode="overwrite"):
        write_deltalake(f"s3://lake/{name}", table, mode=mode, storage_options=self.options)

    def get(self, key, default=None):
        try:
            body = self.s3.get_object(Bucket="lake", Key=key)["Body"]
        except ClientError as e:
            if e.response["Error"]["Code"] == "NoSuchKey":
                return default
            raise
        return json.loads(body.read())

    def put(self, key, value):
        self.s3.put_object(Bucket="lake", Key=key, Body=json.dumps(value, ensure_ascii=False, default=str).encode(),
                           ContentType="application/json")

    def keys(self, prefix):
        pages = self.s3.get_paginator("list_objects_v2").paginate(Bucket="lake", Prefix=prefix)
        return [obj["Key"] for page in pages for obj in page.get("Contents", [])]
