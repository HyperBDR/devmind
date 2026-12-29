from django.db import migrations, models

STANDARD_BODY = (
    "This quotation is based on the information currently provided "
    "and collected during the pre-sales stage. Any changes to scope, "
    "environment, requirements, or deployment complexity may result "
    "in adjustments to pricing and delivery timelines.\n"
    "\n"
    "The Professional Services scope covers OnePro product-level "
    "installation, configuration, and deployment activities only. The"
    " customer is responsible for ensuring the target environment is "
    "fully prepared prior to implementation, including but not "
    "limited to network connectivity, firewall and security policy "
    "configuration, required bandwidth, system accessibility, "
    "permissions, credentials, and environment readiness.\n"
    "\n"
    "Any work outside the defined product deployment scope, including"
    " infrastructure rectification, network troubleshooting, third-"
    "party integration, OS/application-level remediation, or "
    "environment preparation, is not included unless otherwise "
    "stated.\n"
    "\n"
    "Please note that the quoted price does not include any cloud "
    "resource consumption costs. All prices quoted are exclusive of "
    "VAT and any applicable taxes."
)


def seed_standard_template(apps, schema_editor):
    template = apps.get_model("quotation", "QuoteRemarksTemplate")
    template.objects.using(schema_editor.connection.alias).get_or_create(
        name="标准报价条款",
        defaults={
            "body": STANDARD_BODY,
            "enabled": True,
            "is_default": True,
        },
    )


class Migration(migrations.Migration):
    dependencies = [
        ("quotation", "0045_independent_authorization_center"),
    ]

    operations = [
        migrations.CreateModel(
            name="QuoteRemarksTemplate",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=120, unique=True)),
                ("body", models.TextField()),
                ("enabled", models.BooleanField(default=True)),
                ("is_default", models.BooleanField(default=False)),
            ],
            options={"ordering": ["-is_default", "id"]},
        ),
        migrations.AddConstraint(
            model_name="quoteremarkstemplate",
            constraint=models.UniqueConstraint(
                fields=["is_default"],
                condition=models.Q(is_default=True),
                name="quote_remarks_one_default",
            ),
        ),
        migrations.AddConstraint(
            model_name="quoteremarkstemplate",
            constraint=models.CheckConstraint(
                condition=models.Q(is_default=False) | models.Q(enabled=True),
                name="quote_remarks_default_enabled",
            ),
        ),
        migrations.RunPython(
            seed_standard_template, migrations.RunPython.noop
        ),
    ]
