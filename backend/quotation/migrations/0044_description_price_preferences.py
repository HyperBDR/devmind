import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("quotation", "0043_hidden_quote_description"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.AddField(
            model_name="quotationitem",
            name="price_candidate_key",
            field=models.TextField(blank=True, default="", db_default=""),
        ),
        migrations.CreateModel(
            name="QuoteDescriptionPrice",
            fields=[
                ("id", models.BigAutoField(
                    auto_created=True, primary_key=True, serialize=False,
                    verbose_name="ID",
                )),
                ("category", models.CharField(
                    choices=[("Software", "Software"), ("Others", "Others")],
                    max_length=8,
                )),
                ("currency", models.CharField(max_length=3)),
                ("candidate_key", models.TextField()),
                ("candidate_label", models.TextField()),
                ("candidate_digest", models.CharField(max_length=64)),
                ("entered_price", models.CharField(max_length=24)),
                ("user", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={"constraints": [
                models.UniqueConstraint(
                    fields=[
                        "user", "category", "currency", "candidate_digest",
                    ],
                    name="quotation_personal_candidate_price",
                ),
            ]},
        ),
    ]
