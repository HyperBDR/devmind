"""Store a signature selected explicitly for the credit note."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("invoice", "0023_creditnote_immutable_document")]

    operations = [
        migrations.AddField(
            model_name="creditnote",
            name="signatory_name",
            field=models.CharField(
                max_length=120, blank=True, default="", db_default=""
            ),
        ),
        migrations.AddField(
            model_name="creditnote",
            name="signatory_title",
            field=models.CharField(
                max_length=120, blank=True, default="", db_default=""
            ),
        ),
        migrations.AddField(
            model_name="creditnote",
            name="issuer_signature",
            field=models.TextField(
                blank=True, default="", db_default=""
            ),
        ),
    ]
