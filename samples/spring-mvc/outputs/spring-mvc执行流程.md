# Spring MVC执行流程

```mermaid
flowchart LR
  browser(["浏览器"])
  dispatcher["DispatcherServlet<br/>前端控制器"]
  handler_mapping["HandlerMapping<br/>处理器映射器"]
  view_resolver["ViewResolver<br/>视图解析器"]
  handler_adapter["HandlerAdapter<br/>处理器适配器"]
  controller["Handler处理器<br/>也称 Controller"]
  view["View<br/>JSP、FreeMarker等"]
  browser -->|"1. HTTP请求"| dispatcher
  dispatcher -->|"2. 请求查找Handler"| handler_mapping
  handler_mapping -->|"3. 返回一个执行链"| dispatcher
  dispatcher -->|"4. 请求适配器"| handler_adapter
  handler_adapter -->|"5. 执行Handler"| controller
  controller -->|"6. 返回ModelAndView"| handler_adapter
  handler_adapter -->|"7. 返回ModelAndView"| dispatcher
  dispatcher -->|"8. 请求视图解析器"| view_resolver
  view_resolver -->|"9. 返回View"| dispatcher
  dispatcher -->|"10. 视图渲染"| view
  view -->|"11. HTTP响应"| browser
```
