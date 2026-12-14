from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("invoice", "0017_invoice_tax_label"),
    ]

    operations = [
        migrations.AddField(
            model_name="invoicedocument",
            name="archive_revision_no",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="invoicedocument",
            name="archive_seller",
            field=models.CharField(
                blank=True, db_default="", default="", max_length=255,
            ),
        ),
        migrations.AddField(
            model_name="invoicedocument",
            name="archive_issuer",
            field=models.CharField(
                blank=True, db_default="", default="", max_length=40,
            ),
        ),
        migrations.AddField(
            model_name="invoicedocument",
            name="archive_connection_id",
            field=models.CharField(
                blank=True, db_default="", default="", max_length=36,
            ),
        ),
        migrations.AddField(
            model_name="invoicedocument",
            name="archive_folder_token",
            field=models.CharField(
                blank=True, db_default="", default="", max_length=255,
            ),
        ),
        migrations.AddField(
            model_name="invoicedocument",
            name="archive_status",
            field=models.CharField(
                blank=True,
                choices=[
                    ("queued", "Queued"),
                    ("upload_failed", "Upload failed"),
                    ("history_failed", "History move pending"),
                    ("completed", "Completed"),
                    ("superseded", "Superseded"),
                ],
                db_default="",
                default="",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="invoicedocument",
            name="archive_error_code",
            field=models.CharField(
                blank=True, db_default="", default="", max_length=100,
            ),
        ),
        migrations.AddField(
            model_name="invoicedocument",
            name="archive_error",
            field=models.CharField(
                blank=True, db_default="", default="", max_length=500,
            ),
        ),
    ]
