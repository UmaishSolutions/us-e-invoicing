from fbr_e_invoicing.master_data import create_fixed_lists


def execute():
    """HS Codes and units need a token: they are fetched from FBR E-Invoicing Setup."""
    create_fixed_lists()
