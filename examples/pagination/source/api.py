def list_orders(page_size=None):
    size = 20 if page_size is None else page_size
    return {"pageSize": size, "ids": list(range(1, 36))[:size]}
