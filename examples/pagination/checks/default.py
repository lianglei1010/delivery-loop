import runpy
old=runpy.run_path('../base/api.py')['list_orders'](None)
new=runpy.run_path('api.py')['list_orders'](None)
print('baseline',old,'candidate',new)
assert old==new==dict(pageSize=20,ids=list(range(1,21)))
