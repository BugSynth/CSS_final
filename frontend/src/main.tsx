import { createRoot } from "react-dom/client";
import "./style.css";

const root = createRoot(document.getElementById("root")!);
const demo = new URLSearchParams(location.search).has("demo");
if (demo) {
  void import("./Demo").then(({ default: Demo }) => root.render(<Demo />)).catch(showLoadError);
} else {
  void import("./Workspace").then(({ Workspace }) => root.render(<Workspace />)).catch(showLoadError);
}

function showLoadError() {
  root.render(<main className="wrap empty" role="alert">工作台暂时无法加载。<button onClick={() => location.reload()}>重新加载</button></main>);
}
