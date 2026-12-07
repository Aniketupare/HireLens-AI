from django.contrib.admin.apps import AdminConfig
from django.contrib.auth.apps import AuthConfig
from django.contrib.contenttypes.apps import ContentTypesConfig


class MongoAdminConfig(AdminConfig):
    """Admin AppConfig using MongoDB ObjectId primary keys."""

    default_auto_field = "django_mongodb_backend.fields.ObjectIdAutoField"


class MongoAuthConfig(AuthConfig):
    """Auth AppConfig using MongoDB ObjectId primary keys."""

    default_auto_field = "django_mongodb_backend.fields.ObjectIdAutoField"


class MongoContentTypesConfig(ContentTypesConfig):
    """ContentTypes AppConfig using MongoDB ObjectId primary keys."""

    default_auto_field = "django_mongodb_backend.fields.ObjectIdAutoField"
