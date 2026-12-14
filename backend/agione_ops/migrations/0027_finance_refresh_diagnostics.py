from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("agione_ops", "0026_native_snapshot_chunks")]

    operations = [
        migrations.AddField(
            model_name="nativefinancerun",
            name="diagnostic",
            field=models.JSONField(blank=True, default=dict, db_default={}),
        ),
        migrations.AddField(
            model_name="nativefinanceprojection",
            name="preview",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="nativefinanceprojection",
            name="diagnostic",
            field=models.JSONField(blank=True, default=dict, db_default={}),
        ),
    ]
