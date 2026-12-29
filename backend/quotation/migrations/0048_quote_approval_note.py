from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("quotation", "0047_merge_quote_approval_and_remarks")]

    operations = [
        migrations.AddField(
            model_name="quoteapproval",
            name="approval_note",
            field=models.TextField(blank=True, default=""),
        ),
    ]
