from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("quotation", "0041_entered_decimal_precision"),
    ]

    operations = [
        migrations.AddField(
            model_name="quotation",
            name="issuer_contact_user_id",
            field=models.PositiveBigIntegerField(
                blank=True, null=True, db_index=True,
            ),
        ),
    ]
