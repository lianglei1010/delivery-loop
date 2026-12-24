import runpy
old=runpy.run_path('../base/api.py')['list_orders'](5)
new=runpy.run_path('api.py')['list_orders'](5)
print('baseline',old,'candidate',new)
assert old==new==dict(pageSize=5,ids=list(range(1,6)))
