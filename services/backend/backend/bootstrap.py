from .config import Settings
from .repository import migrate
from .storage import S3Storage


def main() -> None:
    settings = Settings.from_env()
    migrate(settings.database_url)
    storage = S3Storage(
        settings.s3_endpoint_url,
        settings.s3_region,
        settings.s3_access_key,
        settings.s3_secret_key,
        settings.s3_bucket,
    )
    storage.ensure_bucket()
    print("Database schema and audio bucket are ready")


if __name__ == "__main__":
    main()
