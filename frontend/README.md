# 合席 · 多人聚餐工作台

A 维护此目录。前端使用独立 package.json 和 pnpm-lock.yaml。按仓库环境约定启用 Node 24.22.3 和 pnpm 11.28.5，在 frontend 目录运行以下命令。

```powershell
corepack pnpm@11.28.5 install --frozen-lockfile --ignore-scripts
corepack pnpm@11.28.5 dev --host 127.0.0.1 --port 5174
corepack pnpm@11.28.5 build
```

## 演示范围

首页默认演示上海四人聚餐。编辑条件可修改城市、人数、人均、必选菜系和成员偏好。试着将成员 1 改为川菜，再对比上版。通过输入框发送“人均改为 100 元”，检查待核实与排除原因。查看依据可展开成员得分和合成评论。版本记录限当前页面，新建和刷新清空。执行轨迹和单角色输出用于预览。

## B 侧交接

src/api.ts 中 httpClient 预留健康检查、创建及读取会话、补充消息、事件增量、单角色运行。默认页面使用同步合成样例和定时播放。没有调用后端、真实模型或地图。三城复用相同的虚构门店。演示分数及自然语言规则仅用于界面交互，不能作为实验数据。真实页面应从 SessionView 及 EventPage 读取状态，使用后端排名、证据、版本和核验结果，409 时重新取会话。单角色目前展示简化预览，真实调用需传完整 AgentInput。需与 B 确认评论摘要展示权限和证据回查接口。

## 图片来源

餐厅照片来自 Unsplash，仅用于展示菜品，与数据集门店无关联。顶部插画为项目自绘 SVG。

- [0.jpg](https://images.unsplash.com/photo-1563245372-f21724e3856d)
- [1.jpg](https://images.unsplash.com/photo-1552611052-33e04de081de)
- [2.jpg](https://images.unsplash.com/photo-1569058242253-92a9c755a0ec)
- [3.jpg](https://images.unsplash.com/photo-1555126634-323283e090fa)
- [4.jpg](https://images.unsplash.com/photo-1512058564366-18510be2db19)
- [7.jpg](https://images.unsplash.com/photo-1541696432-82c6da8ce7bf)
- [8.jpg](https://images.unsplash.com/photo-1585032226651-759b368d7246)
