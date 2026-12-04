import shutil
import tempfile

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import User
from tickets.models import Category, Ticket, TicketAttachment, TicketComment

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
PDF = b"%PDF-1.7\n" + b"x" * 100

TEMP_MEDIA = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class AttachmentTestCase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user("staff@maforigroup.co.za", "x")
        cls.other = User.objects.create_user("other@maforigroup.co.za", "x")
        cls.agent = User.objects.create_user("agent@maforigroup.co.za", "x", role=User.Role.AGENT)
        cls.category = Category.objects.create(name="Software")
        cls.ticket = Ticket.objects.create(
            subject="Excel crashes", description="d", category=cls.category, requester=cls.staff
        )

    def upload(self, name="screenshot.png", content=PNG, **kwargs):
        return SimpleUploadedFile(name, content, content_type=kwargs.get("content_type", "image/png"))

    def attach(self, upload=None, comment=None, by=None):
        return TicketAttachment.create_from_upload(
            upload or self.upload(), self.ticket, by or self.staff, comment=comment
        )


class CheckUploadTests(AttachmentTestCase):
    def test_saves_under_a_random_name_and_keeps_the_original_for_display(self):
        att = self.attach(self.upload("My Screenshot.PNG"))
        self.assertEqual(att.original_name, "My Screenshot.PNG")
        self.assertRegex(att.file.name, rf"^tickets/{self.ticket.pk}/[0-9a-f]{{32}}\.png$")
        self.assertEqual(att.size, len(PNG))
        self.assertEqual(att.content_type, "image/png")

    def test_allowed_types_pass(self):
        TicketAttachment.check_upload(self.upload("report.pdf", PDF, content_type="application/pdf"))
        TicketAttachment.check_upload(self.upload("error.log", b"Traceback ...", content_type="text/plain"))

    def test_blocked_types_fail(self):
        for name in ("virus.exe", "script.js", "page.html", "macro.docm", "no_extension"):
            with self.assertRaises(ValidationError, msg=name):
                TicketAttachment.check_upload(self.upload(name, b"MZ\x90\x00"))

    def test_a_renamed_file_that_isnt_really_that_type_fails(self):
        with self.assertRaises(ValidationError) as caught:
            TicketAttachment.check_upload(self.upload("photo.png", b"MZ\x90\x00 this is an exe"))
        self.assertEqual(caught.exception.code, "mismatch")

    def test_size_limits(self):
        with self.assertRaises(ValidationError):
            TicketAttachment.check_upload(self.upload("big.txt", b"x" * (TicketAttachment.MAX_SIZE + 1)))
        with self.assertRaises(ValidationError):
            TicketAttachment.check_upload(self.upload("empty.txt", b""))

    def test_maximum_per_ticket(self):
        for _ in range(TicketAttachment.MAX_PER_TICKET):
            self.attach()
        with self.assertRaises(ValidationError) as caught:
            self.attach()
        self.assertEqual(caught.exception.code, "too_many")


class VisibleToTests(AttachmentTestCase):
    def test_who_sees_what(self):
        on_ticket = self.attach()
        public = TicketComment.objects.create(ticket=self.ticket, author=self.agent, body="See attached")
        on_public = self.attach(comment=public, by=self.agent)
        note = TicketComment.objects.create(ticket=self.ticket, author=self.agent, body="Internal", is_internal=True)
        on_note = self.attach(comment=note, by=self.agent)

        self.assertEqual(set(TicketAttachment.objects.visible_to(self.agent)), {on_ticket, on_public, on_note})
        self.assertEqual(set(TicketAttachment.objects.visible_to(self.staff)), {on_ticket, on_public})
        self.assertFalse(TicketAttachment.objects.visible_to(self.other).exists())
        self.assertFalse(TicketAttachment.objects.visible_to(None).exists())


class TwoFactorTests(TestCase):
    def test_admins_need_it_and_have_it_once_a_device_is_confirmed(self):
        admin = User.objects.create_user("admin@maforigroup.co.za", "x", role=User.Role.ADMIN)
        agent = User.objects.create_user("agent@maforigroup.co.za", "x", role=User.Role.AGENT)
        self.assertTrue(admin.needs_two_factor)
        self.assertFalse(agent.needs_two_factor)
        self.assertFalse(admin.has_two_factor)
        device = TOTPDevice.objects.create(user=admin, name="Phone", confirmed=False)
        self.assertFalse(admin.has_two_factor)
        device.confirmed = True
        device.save()
        self.assertTrue(admin.has_two_factor)
