from datetime import timedelta
from unittest import mock

from django.contrib.admin.sites import site
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import EmailVerificationCode, TooManyCodes, User

Code = EmailVerificationCode


class CodeTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("new.person@maforigroup.co.za", "Long-pass-2026", is_active=False)
        cls.other = User.objects.create_user("other@maforigroup.co.za", "Long-pass-2026", is_active=False)


class IssueTests(CodeTestCase):
    def test_gives_a_six_digit_code_and_stores_only_a_hash(self):
        row, plain = Code.objects.issue(self.user, ip_address="196.25.1.10")
        self.assertRegex(plain, r"^\d{6}$")
        self.assertNotIn(plain, row.code_hash)
        self.assertEqual(len(row.code_hash), 64)
        self.assertEqual(row.status, "waiting")
        self.assertAlmostEqual(row.expires_at, timezone.now() + timedelta(minutes=10), delta=timedelta(seconds=5))

    def test_codes_keep_their_leading_zeros(self):
        with mock.patch("accounts.models.secrets.randbelow", return_value=42):
            _, plain = Code.objects.issue(self.user)
        self.assertEqual(plain, "000042")
        self.assertTrue(Code.objects.check_code(self.user, "000042"))

    def test_same_digits_hash_differently_for_different_people(self):
        self.assertNotEqual(Code.hash_code(self.user, "123456"), Code.hash_code(self.other, "123456"))

    def test_a_new_code_kills_the_old_one(self):
        with mock.patch("accounts.models.secrets.randbelow", side_effect=[111111, 222222]):
            _, old = Code.objects.issue(self.user)
            _, new = Code.objects.issue(self.user)
        self.assertFalse(Code.objects.check_code(self.user, old))
        self.assertTrue(Code.objects.check_code(self.user, new))


class LimitTests(CodeTestCase):
    def test_three_codes_per_person_per_hour(self):
        for _ in range(3):
            Code.objects.issue(self.user)
        self.assertFalse(Code.objects.can_send(self.user))
        with self.assertRaises(TooManyCodes):
            Code.objects.issue(self.user)
        # someone else is unaffected
        Code.objects.issue(self.other)

    def test_limit_resets_after_an_hour(self):
        for _ in range(3):
            Code.objects.issue(self.user)
        Code.objects.update(created_at=timezone.now() - timedelta(hours=1, minutes=1))
        self.assertTrue(Code.objects.can_send(self.user))

    def test_ten_codes_per_ip_address_per_hour(self):
        people = [User.objects.create_user(f"p{i}@maforigroup.co.za", "x", is_active=False) for i in range(11)]
        for person in people[:10]:
            Code.objects.issue(person, ip_address="203.0.113.9")
        with self.assertRaises(TooManyCodes):
            Code.objects.issue(people[10], ip_address="203.0.113.9")
        Code.objects.issue(people[10], ip_address="203.0.113.10")


class CheckTests(CodeTestCase):
    def test_right_code_works_once(self):
        _, plain = Code.objects.issue(self.user)
        self.assertTrue(Code.objects.check_code(self.user, plain))
        self.assertFalse(Code.objects.check_code(self.user, plain))
        self.assertEqual(Code.objects.get().status, "used")

    def test_spaces_are_ignored(self):
        with mock.patch("accounts.models.secrets.randbelow", return_value=123456):
            Code.objects.issue(self.user)
        self.assertTrue(Code.objects.check_code(self.user, " 123 456 "))

    def test_five_wrong_tries_kill_the_code(self):
        _, plain = Code.objects.issue(self.user)
        wrong = "000000" if plain != "000000" else "111111"
        for _ in range(5):
            self.assertFalse(Code.objects.check_code(self.user, wrong))
        self.assertFalse(Code.objects.check_code(self.user, plain))
        self.assertEqual(Code.objects.get().status, "too many tries")

    def test_expired_code_fails(self):
        _, plain = Code.objects.issue(self.user)
        Code.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertFalse(Code.objects.check_code(self.user, plain))
        self.assertEqual(Code.objects.get().status, "expired")

    def test_someone_elses_code_does_not_work(self):
        with mock.patch("accounts.models.secrets.randbelow", side_effect=[333333, 444444]):
            _, theirs = Code.objects.issue(self.other)
            Code.objects.issue(self.user)
        self.assertFalse(Code.objects.check_code(self.user, theirs))

    def test_no_code_at_all_or_blank_input(self):
        self.assertFalse(Code.objects.check_code(self.user, "123456"))
        Code.objects.issue(self.user)
        self.assertFalse(Code.objects.check_code(self.user, ""))
        self.assertFalse(Code.objects.check_code(self.user, None))

    def test_codes_go_when_the_user_is_deleted(self):
        Code.objects.issue(self.user)
        self.user.delete()
        self.assertFalse(Code.objects.exists())


class CodeAdminTests(CodeTestCase):
    def test_read_only_and_never_shows_the_hash(self):
        admin_user = User.objects.create_user("admin@maforigroup.co.za", "x", role=User.Role.ADMIN)
        row, _ = Code.objects.issue(self.user)
        request = RequestFactory().get("/admin/")
        request.user = admin_user
        model_admin = site._registry[Code]
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request))
        self.assertFalse(model_admin.has_delete_permission(request))

        self.client.force_login(admin_user)
        listing = self.client.get(reverse("admin:accounts_emailverificationcode_changelist"))
        self.assertContains(listing, "new.person@maforigroup.co.za")
        detail = self.client.get(reverse("admin:accounts_emailverificationcode_change", args=[row.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertNotContains(detail, row.code_hash)
