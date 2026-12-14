from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("invoice", "0018_invoice_pdf_archive")]
    operations = [
        migrations.AddField(
            "invoice", "input_decimals",
            models.JSONField(blank=True, default=dict, db_default={}),
        ),
        migrations.AddField(
            "invoiceitem", "input_decimals",
            models.JSONField(blank=True, default=dict, db_default={}),
        ),
    ]
