from demo.records.status import lookup_status


def export_status(record):
    return lookup_status(record)["label"].upper()
