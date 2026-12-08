import hashlib
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand

from accounts.models import Organization
from core.storage import MongoGridFSBucketStorage
from onboarding.models import JoiningDocument, OfferLetter
from recruitment.models import ResumeDocument


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Command(BaseCommand):
    help = (
        "Safely copy existing local media/protected files into MongoDB GridFS "
        "with SHA-256 verification. Never deletes source files automatically."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Inspect local files and GridFS state without writing to GridFS.",
        )
        parser.add_argument(
            "--delete-verified-sources",
            action="store_true",
            help="Optionally delete local source files AFTER GridFS copy + SHA-256 verification.",
        )
        parser.add_argument(
            "--yes-i-verified",
            action="store_true",
            help="Explicit safety confirmation required alongside --delete-verified-sources.",
        )

    def handle(self, *args, **options):
        dry_run = bool(options["dry_run"])
        delete_sources = bool(options["delete_verified_sources"])
        confirmed_delete = bool(options["yes_i_verified"])
        if delete_sources and not confirmed_delete:
            self.stderr.write(
                self.style.ERROR(
                    "Refusing to delete local files without explicit --yes-i-verified confirmation."
                )
            )
            return

        protected_bucket = MongoGridFSBucketStorage(
            bucket_name="protected_files", allow_public_url=False
        )
        media_bucket = MongoGridFSBucketStorage(
            bucket_name="media_files", allow_public_url=True
        )

        candidates = []
        for org in Organization.objects.exclude(logo="").exclude(logo__isnull=True):
            if org.logo:
                candidates.append(
                    ("Organization.logo", org.pk, org.logo.name, Path(settings.MEDIA_ROOT), media_bucket)
                )
        for res in ResumeDocument.objects.exclude(file="").exclude(file__isnull=True):
            if res.file:
                candidates.append(
                    (
                        "ResumeDocument.file",
                        res.pk,
                        res.file.name,
                        Path(settings.PROTECTED_UPLOADS_ROOT),
                        protected_bucket,
                    )
                )
        for offer in OfferLetter.objects.exclude(pdf_file="").exclude(pdf_file__isnull=True):
            if offer.pdf_file:
                candidates.append(
                    (
                        "OfferLetter.pdf_file",
                        offer.pk,
                        offer.pdf_file.name,
                        Path(settings.PROTECTED_UPLOADS_ROOT),
                        protected_bucket,
                    )
                )
        for jdoc in JoiningDocument.objects.all():
            if jdoc.file and jdoc.file.name:
                candidates.append(
                    (
                        "JoiningDocument.file",
                        jdoc.pk,
                        jdoc.file.name,
                        Path(settings.PROTECTED_UPLOADS_ROOT),
                        protected_bucket,
                    )
                )
            for item in (jdoc.version_history or []):
                prev_name = item.get("storage_name") or ""
                if prev_name:
                    candidates.append(
                        (
                            "JoiningDocument.version_history",
                            jdoc.pk,
                            prev_name,
                            Path(settings.PROTECTED_UPLOADS_ROOT),
                            protected_bucket,
                        )
                    )

        copied = 0
        already_verified = 0
        missing_local = 0
        deleted_sources = 0

        for label, record_id, storage_name, base_root, bucket in candidates:
            local_path = (base_root / storage_name).resolve()
            if not local_path.is_file():
                if bucket.exists(storage_name):
                    already_verified += 1
                else:
                    missing_local += 1
                    self.stdout.write(
                        self.style.WARNING(
                            f"[MISSING] {label} ({record_id}): {storage_name} not found locally or in GridFS."
                        )
                    )
                continue

            source_bytes = local_path.read_bytes()
            source_hash = _sha256_bytes(source_bytes)

            if dry_run:
                in_gridfs = bucket.exists(storage_name)
                self.stdout.write(
                    f"[DRY-RUN] {label} ({record_id}) -> {storage_name} "
                    f"(size={len(source_bytes)}, in_gridfs={in_gridfs})"
                )
                continue

            if not bucket.exists(storage_name):
                bucket._save(storage_name, ContentFile(source_bytes, name=storage_name))
                copied += 1
            else:
                already_verified += 1

            # Verify GridFS copy checksum before any optional cleanup
            with bucket.open(storage_name, "rb") as gfh:
                gridfs_bytes = gfh.read()
            if _sha256_bytes(gridfs_bytes) != source_hash or len(gridfs_bytes) != len(source_bytes):
                raise RuntimeError(
                    f"Checksum verification failed for {label} ({record_id}): {storage_name}"
                )

            if delete_sources and confirmed_delete:
                local_path.unlink()
                deleted_sources += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"GridFS migration check finished: total={len(candidates)}, copied={copied}, "
                f"verified={already_verified + copied}, missing={missing_local}, deleted_sources={deleted_sources}."
            )
        )
