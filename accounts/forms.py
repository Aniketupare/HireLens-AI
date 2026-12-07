from django import forms
from django.contrib.auth.forms import PasswordChangeForm, PasswordResetForm, SetPasswordForm
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .models import Invitation, Organization, OrganizationMembership, User, UserManager


def _apply_bootstrap_classes(form):
    """Apply consistent Bootstrap form-control/form-select styling to form fields."""
    for field in form.fields.values():
        widget = field.widget
        if isinstance(widget, forms.CheckboxInput):
            widget.attrs.setdefault("class", "form-check-input")
        elif isinstance(widget, forms.Select):
            widget.attrs.setdefault("class", "form-select form-select-sm")
        else:
            widget.attrs.setdefault("class", "form-control form-control-sm")


class LoginForm(forms.Form):
    email = forms.EmailField(
        label="Email address",
        widget=forms.EmailInput(
            attrs={"autocomplete": "email", "placeholder": "name@company.com"}
        ),
    )
    password = forms.CharField(
        label="Password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean_email(self):
        return UserManager.normalize_email(self.cleaned_data["email"])


class CandidateRegistrationForm(forms.Form):
    full_name = forms.CharField(
        label="Full name",
        max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "name"}),
    )
    email = forms.EmailField(
        label="Email address",
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    phone = forms.CharField(
        label="Phone (optional)",
        max_length=30,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "tel"}),
    )
    password1 = forms.CharField(
        label="Password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Confirm password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean_email(self):
        email = UserManager.normalize_email(self.cleaned_data["email"])
        if User.objects.filter(email=email).exists():
            raise ValidationError("An account with this email address already exists.")
        return email

    def clean_password1(self):
        password = self.cleaned_data.get("password1")
        if password:
            validate_password(password)
        return password

    def clean(self):
        cleaned = super().clean()
        p1 = cleaned.get("password1")
        p2 = cleaned.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "The two password fields must match.")
        return cleaned


class OrganizationRegistrationForm(forms.Form):
    full_name = forms.CharField(
        label="Your full name",
        max_length=150,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "name"}),
    )
    email = forms.EmailField(
        label="Your work email",
        required=False,
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    password1 = forms.CharField(
        label="Password",
        strip=False,
        required=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Confirm password",
        strip=False,
        required=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    organization_name = forms.CharField(label="Organization name", max_length=150)
    company_email = forms.EmailField(label="Company contact email")
    website = forms.URLField(label="Website (optional)", required=False)
    industry = forms.CharField(label="Industry (optional)", max_length=100, required=False)
    description = forms.CharField(
        label="Description (optional)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    logo = forms.ImageField(label="Organization logo (optional)", required=False)

    def __init__(self, *args, user=None, **kwargs):
        self.existing_user = user if (user and user.is_authenticated) else None
        super().__init__(*args, **kwargs)
        if self.existing_user is not None:
            for field_name in ("full_name", "email", "password1", "password2"):
                self.fields.pop(field_name, None)
        else:
            for field_name in ("full_name", "email", "password1", "password2"):
                self.fields[field_name].required = True
        _apply_bootstrap_classes(self)

    def clean_email(self):
        email = UserManager.normalize_email(self.cleaned_data.get("email", ""))
        if email and User.objects.filter(email=email).exists():
            raise ValidationError("An account with this email address already exists. Sign in first to register a new organization.")
        return email

    def clean_company_email(self):
        return UserManager.normalize_email(self.cleaned_data["company_email"])

    def clean_logo(self):
        logo = self.cleaned_data.get("logo")
        if logo and logo.size > 2 * 1024 * 1024:
            raise ValidationError("Logo file size must not exceed 2 MB.")
        return logo

    def clean_password1(self):
        password = self.cleaned_data.get("password1")
        if password:
            validate_password(password)
        return password

    def clean(self):
        cleaned = super().clean()
        if self.existing_user is None:
            p1 = cleaned.get("password1")
            p2 = cleaned.get("password2")
            if p1 and p2 and p1 != p2:
                self.add_error("password2", "The two password fields must match.")
        return cleaned


class ProfileUpdateForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["full_name", "phone", "timezone"]
        widgets = {
            "full_name": forms.TextInput(attrs={"autocomplete": "name"}),
            "phone": forms.TextInput(attrs={"autocomplete": "tel"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)


class OrganizationSettingsForm(forms.ModelForm):
    class Meta:
        model = Organization
        fields = ["name", "company_email", "website", "industry", "description", "logo"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean_logo(self):
        logo = self.cleaned_data.get("logo")
        if logo and getattr(logo, "size", 0) > 2 * 1024 * 1024:
            raise ValidationError("Logo file size must not exceed 2 MB.")
        return logo


class InvitationCreateForm(forms.Form):
    email = forms.EmailField(
        label="Invitee email",
        widget=forms.EmailInput(attrs={"placeholder": "colleague@company.com"}),
    )
    role = forms.ChoiceField(
        label="Organization role",
        choices=OrganizationMembership.Role.choices,
    )

    def __init__(self, *args, organization=None, **kwargs):
        self.organization = organization
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean_email(self):
        email = UserManager.normalize_email(self.cleaned_data["email"])
        if self.organization is not None:
            existing_user = User.objects.filter(email=email).first()
            if existing_user and OrganizationMembership.objects.filter(
                organization=self.organization,
                user=existing_user,
            ).exists():
                raise ValidationError("This user already has a membership in your organization.")
            pending_qs = Invitation.objects.filter(
                organization=self.organization,
                email=email,
                status=Invitation.Status.PENDING,
            )
            for inv in pending_qs:
                if not inv.is_expired:
                    raise ValidationError(
                        "An active pending invitation already exists for this email. Revoke it first to re-invite."
                    )
        return email


class InvitationAcceptNewUserForm(forms.Form):
    full_name = forms.CharField(
        label="Full name",
        max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "name"}),
    )
    password1 = forms.CharField(
        label="Create password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Confirm password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean_password1(self):
        password = self.cleaned_data.get("password1")
        if password:
            validate_password(password)
        return password

    def clean(self):
        cleaned = super().clean()
        p1 = cleaned.get("password1")
        p2 = cleaned.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "The two password fields must match.")
        return cleaned


class StyledPasswordResetForm(PasswordResetForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)


class StyledSetPasswordForm(SetPasswordForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)


class StyledPasswordChangeForm(PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)
