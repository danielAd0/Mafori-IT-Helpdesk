"""Attachments through the pages (upload with a ticket or a comment, download only if allowed)
and the queue's overdue filter."""

import shutil
import tempfile
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from tickets.models import Category, Location, Ticket, TicketAttachment, TicketComment

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
TEMP_MEDIA = tempfile.mkdtemp()


def upload(name="screenshot.png", content=PNG):
    return SimpleUploadedFile(name, content, content_type="image/png")


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class AttachmentPageTestCase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user("staff@maforigroup.co.za", "Pass-word-2026")
        cls.other = User.objects.create_user("other@maforigroup.co.za", "Pass-word-2026")
        cls.agent = User.objects.create_user("agent@maforigroup.co.za", "Pass-word-2026", role=User.Role.AGENT)
        cls.category = Category.objects.create(name="Software")
        cls.location = Location.objects.create(name="Head office")

    def setUp(self):
        self.ticket = Ticket.objects.create(
            subject="Excel crashes", description="d", category=self.category, requester=self.staff
        )

    def attach(self, comment=None, by=None):
        return TicketAttachment.create_from_upload(upload(), self.ticket, by or self.staff, comment=comment)

    def download_url(self, attachment):
        return reverse("tickets:attachment_download", args=[attachment.pk])

    def ticket_data(self, **extra):
        data = {
            "subject": "Printer jammed",
            "category": self.category.pk,
            "priority": "MEDIUM",
            "description": "Paper stuck",
            "location": self.location.pk,
        }
        data.update(extra)
        return data


class UploadWithTicketTests(AttachmentPageTestCase):
    def test_files_can_be_attached_when_logging_a_ticket(self):
        self.client.force_login(self.staff)
        data = self.ticket_data(attachments=[upload("one.png"), upload("two.png")])
        response = self.client.post(reverse("tickets:ticket_create"), data, follow=True)
        ticket = Ticket.objects.get(subject="Printer jammed")
        self.assertEqual(ticket.attachments.count(), 2)
        self.assertContains(response, "2 files attached")

    def test_no_file_is_fine(self):
        self.client.force_login(self.staff)
        response = self.client.post(reverse("tickets:ticket_create"), self.ticket_data())
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Ticket.objects.get(subject="Printer jammed").attachments.count(), 0)

    def test_a_refused_file_stops_the_ticket_being_logged(self):
        self.client.force_login(self.staff)
        data = self.ticket_data(attachments=upload("virus.exe", b"MZ\x90\x00"))
        response = self.client.post(reverse("tickets:ticket_create"), data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachments", response.context["form"].errors)
        self.assertFalse(Ticket.objects.filter(subject="Printer jammed").exists())


class UploadWithCommentTests(AttachmentPageTestCase):
    def comment_url(self):
        return reverse("tickets:ticket_comment", args=[self.ticket.pk])

    def test_a_file_can_be_attached_to_a_comment(self):
        self.client.force_login(self.staff)
        response = self.client.post(
            self.comment_url(), {"body": "Screenshot attached", "attachments": upload()}, follow=True
        )
        self.assertContains(response, "1 file attached")
        comment = self.ticket.comments.get()
        self.assertEqual(comment.attachments.get().original_name, "screenshot.png")

    def test_a_refused_file_means_no_comment_is_added(self):
        self.client.force_login(self.staff)
        bad = upload("virus.exe", b"MZ\x90\x00")
        response = self.client.post(self.comment_url(), {"body": "Look", "attachments": bad}, follow=True)
        self.assertContains(response, "isn&#x27;t allowed")
        self.assertEqual(self.ticket.comments.count(), 0)
        self.assertEqual(self.ticket.attachments.count(), 0)

    def test_an_employee_cannot_attach_a_file_to_an_internal_note(self):
        self.client.force_login(self.staff)
        data = {"body": "secret", "is_internal": "on", "attachments": upload()}
        self.assertEqual(self.client.post(self.comment_url(), data).status_code, 403)
        self.assertEqual(self.ticket.attachments.count(), 0)

    def test_a_comment_without_text_is_still_refused(self):
        self.client.force_login(self.staff)
        response = self.client.post(self.comment_url(), {"body": "  ", "attachments": upload()}, follow=True)
        self.assertContains(response, "Write a comment first")
        self.assertEqual(self.ticket.attachments.count(), 0)


class DownloadTests(AttachmentPageTestCase):
    def test_the_person_who_logged_the_ticket_can_download_it(self):
        attachment = self.attach()
        self.client.force_login(self.staff)
        response = self.client.get(self.download_url(attachment))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), PNG)
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertIn("screenshot.png", response["Content-Disposition"])
        self.assertEqual(response["Content-Type"], "application/octet-stream")

    def test_it_staff_can_download_any_file(self):
        attachment = self.attach()
        self.client.force_login(self.agent)
        self.assertEqual(self.client.get(self.download_url(attachment)).status_code, 200)

    def test_someone_elses_file_is_a_404(self):
        attachment = self.attach()
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.download_url(attachment)).status_code, 404)

    def test_a_file_on_an_internal_note_is_hidden_from_the_requester(self):
        note = TicketComment.objects.create(ticket=self.ticket, author=self.agent, body="Internal", is_internal=True)
        attachment = self.attach(comment=note, by=self.agent)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.download_url(attachment)).status_code, 404)
        self.client.force_login(self.agent)
        self.assertEqual(self.client.get(self.download_url(attachment)).status_code, 200)

    def test_anonymous_users_are_sent_to_login(self):
        attachment = self.attach()
        response = self.client.get(self.download_url(attachment))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith(reverse("accounts:login")))

    def test_a_file_missing_from_storage_is_a_404(self):
        attachment = self.attach()
        attachment.file.storage.delete(attachment.file.name)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.download_url(attachment)).status_code, 404)

    def test_the_download_only_accepts_get(self):
        attachment = self.attach()
        self.client.force_login(self.staff)
        self.assertEqual(self.client.post(self.download_url(attachment)).status_code, 405)


class TicketPageContextTests(AttachmentPageTestCase):
    def test_the_page_gets_the_files_the_person_may_see(self):
        note = TicketComment.objects.create(ticket=self.ticket, author=self.agent, body="Internal", is_internal=True)
        on_ticket = self.attach()
        on_note = self.attach(comment=note, by=self.agent)
        detail = reverse("tickets:ticket_detail", args=[self.ticket.pk])

        self.client.force_login(self.agent)
        self.assertEqual(set(self.client.get(detail).context["attachments"]), {on_ticket, on_note})
        self.client.force_login(self.staff)
        self.assertEqual(set(self.client.get(detail).context["attachments"]), {on_ticket})

    def test_the_page_gets_the_list_of_allowed_file_types(self):
        self.client.force_login(self.staff)
        accept = self.client.get(reverse("tickets:ticket_detail", args=[self.ticket.pk])).context["attachment_accept"]
        self.assertIn(".png", accept.split(","))
        self.assertIn(".pdf", accept.split(","))
        self.assertNotIn(".exe", accept.split(","))


class QueueOverdueTests(AttachmentPageTestCase):
    def setUp(self):
        super().setUp()
        past = timezone.now() - timedelta(hours=1)
        future = timezone.now() + timedelta(days=1)
        self.late = self.make("Late", due_at=past)
        self.late_high = self.make("Late and high", due_at=past, priority="HIGH")
        self.on_time = self.make("On time", due_at=future)
        self.on_hold = self.make("Late but on hold", due_at=past, status="ON_HOLD", assigned_to=self.agent)
        self.client.force_login(self.agent)
        self.url = reverse("tickets:queue")

    def make(self, subject, **fields):
        ticket = Ticket.objects.create(subject=subject, description="d", category=self.category, requester=self.staff)
        Ticket.objects.filter(pk=ticket.pk).update(**fields)
        return ticket

    def subjects(self, response):
        return {ticket.subject for ticket in response.context["tickets"]}

    def test_the_overdue_filter_shows_only_overdue_tickets_waiting_on_it(self):
        response = self.client.get(self.url, {"overdue": "1"})
        self.assertTrue(response.context["overdue"])
        self.assertEqual(self.subjects(response), {"Late", "Late and high"})

    def test_without_the_filter_everything_is_listed(self):
        response = self.client.get(self.url)
        self.assertFalse(response.context["overdue"])
        self.assertIn("On time", self.subjects(response))

    def test_the_overdue_filter_keeps_the_other_filters(self):
        response = self.client.get(self.url, {"overdue": "1", "priority": "HIGH"})
        self.assertEqual(self.subjects(response), {"Late and high"})

    def test_the_overdue_count_ignores_the_filters(self):
        for params in ({}, {"overdue": "1"}, {"priority": "HIGH"}):
            self.assertEqual(self.client.get(self.url, params).context["overdue_count"], 2, params)

    def test_anything_but_1_is_ignored(self):
        response = self.client.get(self.url, {"overdue": "yes"})
        self.assertFalse(response.context["overdue"])
