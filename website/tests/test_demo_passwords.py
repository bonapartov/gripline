from django.contrib.auth.models import User
from django.core.management import call_command

import pytest

from demo.management.commands.setup_demo_accounts import rotate_demo_passwords


pytestmark = pytest.mark.django_db


def test_rotate_demo_passwords_updates_only_demo_users(monkeypatch):
    monkeypatch.setenv('GRIPLINE_DEMO_PASSWORD', 'RotatedPassword123!')
    demo = User.objects.create_user('demo_pilot_1@email.ru', 'demo_pilot_1@email.ru')
    demo.set_password('DemoGripline2026!')
    demo.save()
    regular = User.objects.create_user('regular@example.com', 'regular@example.com', 'keep-password')

    count = rotate_demo_passwords()

    assert count == 1
    demo.refresh_from_db()
    regular.refresh_from_db()
    assert demo.check_password('RotatedPassword123!')
    assert not demo.check_password('DemoGripline2026!')
    assert regular.check_password('keep-password')


def test_rotate_demo_passwords_dry_run(monkeypatch):
    monkeypatch.setenv('GRIPLINE_DEMO_PASSWORD', 'RotatedPassword123!')
    demo = User.objects.create_user('demo_team_1@email.ru', 'demo_team_1@email.ru', 'old-password')

    assert rotate_demo_passwords(dry_run=True) == 1

    demo.refresh_from_db()
    assert demo.check_password('old-password')


def test_rotate_demo_passwords_command(monkeypatch):
    monkeypatch.setenv('GRIPLINE_DEMO_PASSWORD', 'RotatedPassword123!')
    demo = User.objects.create_user('demo_org_1@email.ru', 'demo_org_1@email.ru', 'old-password')

    call_command('rotate_demo_passwords')

    demo.refresh_from_db()
    assert demo.check_password('RotatedPassword123!')
