"""业务路由汇总：专用编排路由在前，通用资源路由在后做动态分派。"""
from app.routers import cross_module, recheck, resource

# 顺序很重要：recheck 中的 /api/water_quality/{id}/formal-evidence 等
# 固定子路径必须先于 resource 的 /api/{module}/{entry_id} 动态路由注册，
# 否则 "formal-evidence" 会被当作 entry_id 触发 int 校验 422。
ROUTERS = [cross_module, recheck, resource]
