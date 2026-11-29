# Spring MVC执行流程

```mermaid
flowchart LR
  n_browser(["浏览器"])
  n_dispatcher["DispatcherServlet<br/>前端控制器"]
  n_handler_mapping["HandlerMapping<br/>处理器映射器"]
  n_view_resolver["ViewResolver<br/>视图解析器"]
  n_handler_adapter["HandlerAdapter<br/>处理器适配器"]
  n_controller["Handler处理器<br/>也称 Controller"]
  n_view["View<br/>JSP、FreeMarker等"]
  n_browser -->|"1. HTTP请求"| n_dispatcher
  n_dispatcher -->|"2. 请求查找Handler"| n_handler_mapping
  n_handler_mapping -->|"3. 返回一个执行链"| n_dispatcher
  n_dispatcher -->|"4. 请求适配器"| n_handler_adapter
  n_handler_adapter -->|"5. 执行Handler"| n_controller
  n_controller -->|"6. 返回ModelAndView"| n_handler_adapter
  n_handler_adapter -->|"7. 返回ModelAndView"| n_dispatcher
  n_dispatcher -->|"8. 请求视图解析器"| n_view_resolver
  n_view_resolver -->|"9. 返回View"| n_dispatcher
  n_dispatcher -->|"10. 视图渲染"| n_view
  n_view -->|"11. HTTP响应"| n_browser
```
