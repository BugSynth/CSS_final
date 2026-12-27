import { defineConfig } from "vite";

const proxy = { "/api": process.env.HEXI_API || "http://127.0.0.1:8000" };
export default defineConfig({ server: { proxy }, preview: { proxy } });
