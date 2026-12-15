import os

from django.core.wsgi import get_wsgi_application

from routes.engine import data

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
application = get_wsgi_application()

# Warm the immutable snapshots before serving traffic, without external calls.
data()
