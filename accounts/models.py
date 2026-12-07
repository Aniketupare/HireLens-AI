import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.text import slugify


class UserManager(BaseUserManager):
    """Custom manager for email-based User accounts."""

    use_in_migrations = True

    @classmethod
    def normalize_email(cls, email):
        return (email or "").strip().lower()

    def _create_user(self, email, full_name, password, **extra_fields):
        if not email:
            raise ValueError("An email address is required.")
        if not full_name or not full_name.strip():
            raise ValueError("Full name is required.")
        normalized_email = self.normalize_email(email)
        user = self.model(
            email=normalized_email,
            full_name=full_name.strip(),
            **extra_fields,
        )
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, full_name, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        extra_fields.setdefault("platform_role", User.PlatformRole.STANDARD)
        return self._create_user(email, full_name, password, **extra_fields)

    def create_superuser(self, email, full_name, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        extra_fields["platform_role"] = User.PlatformRole.SUPER_ADMIN

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")
        return self._create_user(email, full_name, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    """Platform user authenticated by normalized email with ObjectId primary key."""

    class PlatformRole(models.TextChoices):
        STANDARD = "standard", "Standard User"
        SUPER_ADMIN = "super_admin", "Super Admin"

    email = models.EmailField(unique=True, max_length=254)
    full_name = models.CharField(max_length=150)
    phone = models.CharField(max_length=30, blank=True)
    timezone = models.CharField(max_length=64, default="UTC")
    platform_role = models.CharField(
        max_length=20,
        choices=PlatformRole.choices,
        default=PlatformRole.STANDARD,
    )
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "user"
        verbose_name_plural = "users"

    def save(self, *args, **kwargs):
        self.email = UserManager.normalize_email(self.email)
        self.full_name = (self.full_name or "").strip()
        super().save(*args, **kwargs)

    def get_full_name(self):
        return self.full_name

    def get_short_name(self):
        parts = self.full_name.split()
        return parts[0] if parts else self.email

    @property
    def is_super_admin(self) -> bool:
        return bool(self.is_superuser or self.platform_role == self.PlatformRole.SUPER_ADMIN)

    def __str__(self):
        return f"{self.full_name} ({self.email})"


class Organization(models.Model):
    """Tenant workspace representing a hiring organization."""

    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=160, unique=True)
    company_email = models.EmailField(max_length=254)
    website = models.URLField(blank=True)
    industry = models.CharField(max_length=100, blank=True)
    description = models.TextField(blank=True)
    logo = models.ImageField(upload_to="org_logos/", blank=True, null=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_organizations",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["is_active", "name"]),
        ]

    @classmethod
    def generate_unique_slug(cls, name: str, exclude_pk=None) -> str:
        base_slug = slugify(name) or "organization"
        base_slug = base_slug[:140]
        candidate = base_slug
        counter = 2
        qs = cls.objects.all()
        if exclude_pk is not None:
            qs = qs.exclude(pk=exclude_pk)
        while qs.filter(slug=candidate).exists():
            suffix = f"-{counter}"
            candidate = f"{base_slug[:160 - len(suffix)]}{suffix}"
            counter += 1
        return candidate

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        self.company_email = UserManager.normalize_email(self.company_email)
        if not self.slug:
            self.slug = self.generate_unique_slug(self.name, exclude_pk=self.pk)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class OrganizationMembership(models.Model):
    """Organization-scoped role assignment for a user."""

    class Role(models.TextChoices):
        SENIOR_HR = "senior_hr", "Senior HR / Organization Admin"
        HR = "hr", "HR"
        INTERVIEWER = "interviewer", "Interviewer"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    role = models.CharField(max_length=20, choices=Role.choices)
    title = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-joined_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "user"],
                name="unique_organization_user_membership",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "role", "is_active"]),
            models.Index(fields=["user", "is_active"]),
        ]

    @property
    def is_senior_hr(self) -> bool:
        return self.role == self.Role.SENIOR_HR

    @property
    def is_hr_staff(self) -> bool:
        return self.role in {self.Role.SENIOR_HR, self.Role.HR}

    def clean(self):
        super().clean()
        if (
            self.organization_id
            and self.user_id
            and OrganizationMembership.objects.filter(
                organization=self.organization, user=self.user
            )
            .exclude(pk=self.pk)
            .exists()
        ):
            raise ValidationError("This user is already a member of the organization.")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.user.email} @ {self.organization.slug} ({self.role})"


class Invitation(models.Model):
    """Single-use, expiring token invitation for HR and Interviewer onboarding."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        REVOKED = "revoked", "Revoked"
        EXPIRED = "expired", "Expired"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="invitations",
    )
    email = models.EmailField(max_length=254)
    role = models.CharField(
        max_length=20,
        choices=OrganizationMembership.Role.choices,
    )
    token = models.CharField(max_length=64, unique=True, db_index=True)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="sent_invitations",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    expires_at = models.DateTimeField()
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="accepted_invitations",
    )
    accepted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["organization", "status", "created_at"]),
            models.Index(fields=["email", "status"]),
        ]

    @staticmethod
    def default_expiry():
        return timezone.now() + timedelta(days=7)

    @property
    def is_expired(self) -> bool:
        return timezone.now() >= self.expires_at

    def is_usable(self) -> tuple[bool, str]:
        if self.status == self.Status.REVOKED:
            return False, "This invitation has been revoked."
        if self.status == self.Status.ACCEPTED:
            return False, "This invitation has already been used."
        if self.status == self.Status.EXPIRED or self.is_expired:
            return False, "This invitation has expired."
        if not self.organization.is_active:
            return False, "The inviting organization is currently inactive."
        return True, ""

    def save(self, *args, **kwargs):
        self.email = UserManager.normalize_email(self.email)
        if not self.token:
            self.token = secrets.token_urlsafe(32)
        if not self.expires_at:
            self.expires_at = self.default_expiry()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Invite {self.email} -> {self.organization.name} ({self.role})"


class LoginAttempt(models.Model):
    """Database-backed brute-force protection for email/IP login pairs."""

    MAX_FAILURES = 5
    LOCKOUT_MINUTES = 15

    identifier = models.CharField(max_length=255, unique=True)
    failed_count = models.PositiveSmallIntegerField(default=0)
    window_started_at = models.DateTimeField(default=timezone.now)
    locked_until = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def build_identifier(cls, email: str, ip_address: str) -> str:
        normalized = UserManager.normalize_email(email)
        ip = (ip_address or "unknown").strip()[:64]
        return f"{normalized}|{ip}"[:255]

    def is_locked(self) -> bool:
        if not self.locked_until:
            return False
        if timezone.now() >= self.locked_until:
            self.reset()
            return False
        return True

    def register_failure(self):
        now = timezone.now()
        window_cutoff = self.window_started_at + timedelta(minutes=self.LOCKOUT_MINUTES)
        if now > window_cutoff:
            self.failed_count = 1
            self.window_started_at = now
            self.locked_until = None
        else:
            self.failed_count += 1
            if self.failed_count >= self.MAX_FAILURES:
                self.locked_until = now + timedelta(minutes=self.LOCKOUT_MINUTES)
        self.save()

    def reset(self):
        self.failed_count = 0
        self.window_started_at = timezone.now()
        self.locked_until = None
        self.save()

    def __str__(self):
        return f"{self.identifier} ({self.failed_count})"
