from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("quotation", "0039_preserve_legacy_vat_subtotal"),
    ]

    operations = [
        migrations.AddField(
            model_name="exportjob",
            name="automatic_archive",
            field=models.BooleanField(default=False, db_default=False),
        ),
    ]
