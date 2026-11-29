"""Production settings must fail closed when the environment is incomplete."""
from django.test import SimpleTestCase

from .tests import PROD_ENV, run_python

# What a server process (gunicorn) does: load the settings without going through manage.py
LOAD = ("import os, django; os.environ['DJANGO_SETTINGS_MODULE']='core.settings'; django.setup();"
        "from django.conf import settings as s; print(s.DEBUG)")


class FailClosedTests(SimpleTestCase):
    def test_server_process_without_environment_refuses_to_start(self):
        r = run_python(['-c', LOAD], {})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('Set the SECRET_KEY', r.stderr)

    def test_placeholder_secret_is_refused(self):
        r = run_python(['-c', LOAD], {**PROD_ENV, 'SECRET_KEY': 'change-me'})
        self.assertNotEqual(r.returncode, 0)

    def test_debug_is_off_unless_asked_for(self):
        env = {k: v for k, v in PROD_ENV.items() if k != 'DEBUG'}
        r = run_python(['-c', LOAD], env)
        self.assertEqual(r.stdout.strip(), 'False', r.stderr)

    def test_manage_py_still_works_locally_without_environment(self):
        r = run_python(['manage.py', 'check'], {})
        self.assertEqual(r.returncode, 0, r.stderr)
