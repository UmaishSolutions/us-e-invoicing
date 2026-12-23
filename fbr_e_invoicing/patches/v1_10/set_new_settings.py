from fbr_e_invoicing.patches.v1_8.move_company_settings import set_new_settings


def execute():
    set_new_settings()
