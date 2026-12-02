from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.admin.sites import site
from django.contrib.auth.hashers import check_password
from django.core.management import call_command
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import PendingSignup, TooManySignups, User

Signup = PendingSignup
EMAIL = "new.person@maforigroup.co.za"


def issue(email=EMAIL, ip=None, code=None):
    if code is None:
        return Signup.objects.issue(email, "Lebo", "Mokoena", "Long-pass-2026", ip_address=ip)
    with mock.patch("accounts.models.secrets.randbelow", return_value=code):
        return Signup.objects.issue(email, "Lebo", "Mokoena", "Long-pass-2026", ip_address=ip)


class IssueTests(TestCase):
    def test_saves_the_details_and_only_hashes(self):
        row, plain = issue(ip="196.25.1.10")
        self.assertRegex(plain, r"^\d{6}$")
        self.assertEqual((row.email, row.first_name, row.last_name), (EMAIL, "Lebo", "Mokoena"))
        self.assertNotIn(plain, row.code_hash)
        self.assertNotIn("Long-pass-2026", row.password_hash)
        self.assertTrue(check_password("Long-pass-2026", row.password_hash))
        self.assertEqual(row.status, "waiting")
        self.assertAlmostEqual(row.expires_at, timezone.now() + timedelta(minutes=10), delta=timedelta(seconds=5))

    def test_email_is_tidied(self):
        row, _ = Signup.objects.issue("  New.Person@MaforiGroup.CO.ZA ", "A", "B", "Long-pass-2026")
        self.assertEqual(row.email, EMAIL)

    def test_no_user_is_created(self):
        issue()
        self.assertFalse(User.objects.filter(email=EMAIL).exists())

    def test_codes_keep_their_leading_zeros(self):
        _, plain = issue(code=42)
        self.assertEqual(plain, "000042")
        self.assertIsNotNone(Signup.objects.check_code(EMAIL, "000042"))

    def test_same_digits_hash_differently_for_different_emails(self):
        self.assertNotEqual(Signup.hash_code("a@b.co.za", "123456"), Signup.hash_code("c@d.co.za", "123456"))

    def test_a_new_code_kills_the_old_one(self):
        _, old = issue(code=111111)
        _, new = issue(code=222222)
        self.assertIsNone(Signup.objects.check_code(EMAIL, old))
        self.assertIsNotNone(Signup.objects.check_code(EMAIL, new))


class LimitTests(TestCase):
    def test_three_per_email_per_hour(self):
        for _ in range(3):
            issue()
        self.assertEqual(Signup.objects.recent_for_email(EMAIL), 3)
        self.assertFalse(Signup.objects.can_send(EMAIL))
        with self.assertRaises(TooManySignups):
            issue()
        issue(email="someone.else@maforigroup.co.za")

    def test_limit_resets_after_an_hour(self):
        for _ in range(3):
            issue()
        Signup.objects.update(created_at=timezone.now() - timedelta(minutes=61))
        self.assertTrue(Signup.objects.can_send(EMAIL))

    def test_ten_per_ip_per_hour(self):
        for i in range(10):
            issue(email=f"p{i}@maforigroup.co.za", ip="203.0.113.9")
        self.assertEqual(Signup.objects.recent_for_ip("203.0.113.9"), 10)
        with self.assertRaises(TooManySignups):
            issue(email="p10@maforigroup.co.za", ip="203.0.113.9")
        issue(email="p10@maforigroup.co.za", ip="203.0.113.10")

    def test_no_ip_means_no_ip_limit(self):
        self.assertEqual(Signup.objects.recent_for_ip(None), 0)


class CheckTests(TestCase):
    def test_right_code_returns_the_row_once(self):
        _, plain = issue()
        row = Signup.objects.check_code(EMAIL, plain)
        self.assertEqual(row.email, EMAIL)
        self.assertEqual(row.status, "used")
        self.assertIsNone(Signup.objects.check_code(EMAIL, plain))

    def test_typed_email_and_spaces_are_forgiven(self):
        issue(code=123456)
        self.assertIsNotNone(Signup.objects.check_code(" New.Person@maforigroup.co.za", " 123 456 "))

    def test_five_wrong_tries_kill_the_code(self):
        issue(code=123456)
        for _ in range(5):
            self.assertIsNone(Signup.objects.check_code(EMAIL, "000000"))
        self.assertIsNone(Signup.objects.check_code(EMAIL, "123456"))
        self.assertEqual(Signup.objects.get().status, "too many tries")

    def test_expired_code_fails(self):
        _, plain = issue()
        Signup.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertIsNone(Signup.objects.check_code(EMAIL, plain))
        self.assertEqual(Signup.objects.get().status, "expired")

    def test_someone_elses_code_does_not_work(self):
        issue(email="other@maforigroup.co.za", code=333333)
        issue(code=444444)
        self.assertIsNone(Signup.objects.check_code(EMAIL, "333333"))

    def test_no_signup_or_blank_input(self):
        self.assertIsNone(Signup.objects.check_code(EMAIL, "123456"))
        issue()
        self.assertIsNone(Signup.objects.check_code(EMAIL, ""))
        self.assertIsNone(Signup.objects.check_code(EMAIL, None))

    def test_latest_open(self):
        self.assertIsNone(Signup.objects.latest_open(EMAIL))
        issue()
        second, _ = issue()
        self.assertEqual(Signup.objects.latest_open(EMAIL), second)


class PurgeTests(TestCase):
    def test_removes_rows_older_than_a_day(self):
        issue()
        old, _ = issue(email="old@maforigroup.co.za")
        Signup.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=1, minutes=1))
        self.assertEqual(Signup.objects.purge_old(), 1)
        self.assertEqual(list(Signup.objects.values_list("email", flat=True)), [EMAIL])

    def test_command(self):
        old, _ = issue()
        Signup.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=2))
        out = StringIO()
        call_command("purge_pending_signups", stdout=out)
        self.assertIn("deleted: 1", out.getvalue())


class PendingSignupAdminTests(TestCase):
    def test_read_only_never_shows_hashes_and_allows_delete(self):
        admin_user = User.objects.create_user("admin@maforigroup.co.za", "x", role=User.Role.ADMIN)
        row, _ = issue()
        request = RequestFactory().get("/admin/")
        request.user = admin_user
        model_admin = site._registry[PendingSignup]
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request))
        self.assertTrue(model_admin.has_delete_permission(request))

        self.client.force_login(admin_user)
        self.assertContains(self.client.get(reverse("admin:accounts_pendingsignup_changelist")), EMAIL)
        detail = self.client.get(reverse("admin:accounts_pendingsignup_change", args=[row.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertNotContains(detail, row.code_hash)
        self.assertNotContains(detail, row.password_hash)
