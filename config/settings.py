import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', 'development-only-change-me')
DEBUG = os.environ.get('DJANGO_DEBUG', '0') == '1'
ALLOWED_HOSTS = os.environ.get('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1,testserver').split(',')
ROOT_URLCONF = 'config.urls'
MIDDLEWARE = ['django.middleware.security.SecurityMiddleware', 'django.middleware.common.CommonMiddleware',
              'django.middleware.csrf.CsrfViewMiddleware', 'django.middleware.clickjacking.XFrameOptionsMiddleware']
INSTALLED_APPS = ['django.contrib.staticfiles', 'routes']
STATIC_URL = 'static/'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'routes', 'OPTIONS': {'MAX_ENTRIES': 64}}}
DATA_UPLOAD_MAX_MEMORY_SIZE = 16384
OSRM_URL = os.environ.get('OSRM_URL', 'https://router.project-osrm.org')

# One JSON event per route request. GUNICORN / reverse proxy access logs are separate.
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'route_console': {'class': 'logging.StreamHandler'}},
    'loggers': {
        'routes.requests': {
            'handlers': ['route_console'],
            'level': os.environ.get('ROUTE_LOG_LEVEL', 'INFO').upper(),
            'propagate': False,
        },
    },
}
