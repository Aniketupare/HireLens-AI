import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from accounts.models import User


class Command(BaseCommand):
    help = (
        "Idempotently bootstrap an initial Super Admin from BOOTSTRAP_ADMIN_EMAIL and "
        "BOOTSTRAP_ADMIN_PASSWORD when no Super Admin exists yet (for free hosts without shell access)."
    )

    def handle(self, *args, **options):
        email = os.getenv("BOOTSTRAP_ADMIN_EMAIL", "").strip()
        password = os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "").strip()
        full_name = os.getenv("BOOTSTRAP_ADMIN_FULL_NAME", "HireLens Platform Admin").strip()

        UserModel = get_user_model()
        has_super_admin = UserModel.objects.filter(
            platform_role=User.PlatformRole.SUPER_ADMIN
        ).exists() or UserModel.objects.filter(is_superuser=True).exists()

        if has_super_admin:
            self.stdout.write("Super Admin account already exists; bootstrap skipped.")
            return

        if not email or not password:
            self.stdout.write(
                "No BOOTSTRAP_ADMIN_EMAIL/BOOTSTRAP_ADMIN_PASSWORD configured; skipping initial admin bootstrap."
            )
            return

        UserModel.objects.create_superuser(
            email=email,
            full_name=full_name or "HireLens Platform Admin",
            password=password,
        )
        self.stdout.write(self.style.SUCCESS("Initial Super Admin created cleanly."))
