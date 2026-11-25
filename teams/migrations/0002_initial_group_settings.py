from django.db import migrations


def create_settings_row(apps, schema_editor):
    """建立唯一一筆組數設定，初始組數為 0（老師尚未開放分組）。"""
    GroupSettings = apps.get_model("teams", "GroupSettings")
    GroupSettings.objects.get_or_create(pk=1, defaults={"group_count": 0})


class Migration(migrations.Migration):
    dependencies = [("teams", "0001_initial")]

    operations = [migrations.RunPython(create_settings_row, migrations.RunPython.noop)]
