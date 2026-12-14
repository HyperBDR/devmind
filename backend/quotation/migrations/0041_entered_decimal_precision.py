from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("quotation", "0040_exportjob_automatic_archive")]
    operations = [
        migrations.AddField(
            "quotation", "input_decimals",
            models.JSONField(blank=True, default=dict, db_default={}),
        ),
        migrations.AddField(
            "quotationitem", "input_decimals",
            models.JSONField(blank=True, default=dict, db_default={}),
        ),
        migrations.AlterField("quotation", "vat_rate", models.DecimalField(default=0, max_digits=7, decimal_places=4)),
        migrations.AlterField("quotation", "custom_total_amount", models.DecimalField(default=0, max_digits=20, decimal_places=4)),
        migrations.AlterField("quotationitem", "qty", models.DecimalField(default=0, max_digits=20, decimal_places=4)),
        migrations.AlterField("quotationitem", "list_price", models.DecimalField(default=0, max_digits=20, decimal_places=4)),
        migrations.AlterField("quotationitem", "net_unit_price", models.DecimalField(default=0, max_digits=20, decimal_places=4)),
    ]
