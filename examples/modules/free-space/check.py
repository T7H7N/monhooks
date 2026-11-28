import shutil


def run(context):
    free = shutil.disk_usage(context["root"]).free
    if free < 256 * 1024 * 1024:
        return {"kind": "warning", "key": "space", "message": "Less than 256 MiB is free."}
