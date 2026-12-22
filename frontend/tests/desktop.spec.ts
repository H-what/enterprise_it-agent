import { test, expect, type Page } from "@playwright/test";
async function login(page: Page, name = "lin.ran") {
  await page.goto("/");
  await page.locator("#username").fill(name);
  await page.locator("#password").fill(process.env.DESK_TEST_PASSWORD!);
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await expect(page.getByText("你好，" + name)).toBeVisible();
}
test("登录、文档上传、引用、恢复草稿、确认、重复提醒、取消与查询", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const click = async (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  await login(page);
  await page.screenshot({ path: "test-results/home.png" });
  await click("上传知识文档");
  await page.getByLabel("选择知识文档").setInputFiles({
    name: "vpn.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("VPN 使用说明：请核实服务器地址与网络状态。"),
  });
  await click("确认上传");
  await expect(page.getByText("vpn.txt 已入库，共 1 个片段。")).toBeVisible();
  await click("关闭");
  await page.getByText("VPN 连接失败", { exact: true }).click();
  await click("vpn.txt");
  await expect(page.getByText(/VPN 使用说明/)).toBeVisible();
  await page.keyboard.press("Escape");
  await click("仍未解决，帮我报修");
  await expect(page.getByText("待确认")).toBeVisible();
  await page.reload();
  await page.locator(".recent>button").first().click();
  await expect(page.getByText("待确认")).toBeVisible();
  await page.screenshot({ path: "test-results/draft.png" });
  await click("确认提交");
  await expect(page.getByText(/已创建工单 IT-/)).toBeVisible();
  await page.getByLabel("输入问题").fill("请帮我报修 VPN");
  await page.getByLabel("输入问题").press("Enter");
  await expect(page.getByText(/以下同类工单/)).toBeVisible();
  await click("取消");
  await expect(page.getByText(/已取消本次/)).toBeVisible();
  await click("新建会话");
  await page.getByText("查询工单", { exact: true }).click();
  await expect(page.locator(".panel")).toHaveCount(1);
  await expect(page.locator(".panel")).toContainText("VPN 无法连接");
  await click("搜索历史会话");
  await page.getByLabel("搜索关键词").fill("VPN");
  await page.locator(".find button").first().click();
  await expect(page.getByText(/已取消本次/)).toBeVisible();
  await expect(page.getByText("确认提交")).toHaveCount(0);
  await click("账号信息");
  await click("退出登录");
  await expect(page.locator("#username")).toBeVisible();
  expect(errors).toEqual([]);
});
test("错误凭据、普通员工权限、会话隔离和过期恢复", async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 720 });
  await page.goto("/");
  await page.screenshot({ path: "test-results/login.png" });
  await page.locator("#username").fill("employee");
  await page.locator("#password").fill("deliberately-wrong");
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("账号或密码错误");
  await login(page, "employee");
  await expect(page.getByText("上传知识文档")).toHaveCount(0);
  await expect(page.getByText("暂无历史会话")).toBeVisible();
  await page.getByText("查询工单", { exact: true }).click();
  await expect(page.getByText("未找到符合条件的记录。")).toBeVisible();
  await page.evaluate(() => sessionStorage.setItem("it-token", "expired"));
  await page.reload();
  await expect(page.getByText(/登录已过期/)).toBeVisible();
});

test("响应丢失后重试复用消息编号，历史分页不重复", async ({ page }) => {
  await login(page, "employee");
  const ids: string[] = [];
  await page.route("**/api/chat", async (route) => {
    ids.push(route.request().postDataJSON().client_message_id);
    if (ids.length === 1) {
      // Lose only the response, after the real backend has committed the turn.
      const response = await route.fetch();
      expect(response.ok()).toBeTruthy();
      await route.abort();
    } else await route.continue();
  });
  const question = "查询我的工单，检查重试";
  await page.getByLabel("输入问题").fill(question);
  await page.getByLabel("发送").click();
  await page.getByRole("button", { name: "重试" }).click();
  await expect(page.getByText("未找到符合条件的记录。")).toBeVisible();
  expect(ids).toHaveLength(2);
  expect(ids[0]).toBeTruthy();
  expect(ids[1]).toBe(ids[0]);
  await expect(
    page.locator(".recent>button").filter({ hasText: question }),
  ).toHaveCount(1);
  await page.route("**/messages", (route) =>
    route.continue({ url: route.request().url() + "?limit=1" }),
  );
  await page.getByLabel("刷新会话").click();
  await page.getByText("加载更早消息").click();
  await expect(page.locator(".me")).toHaveText(question);
  await expect(page.locator("article")).toHaveCount(1);
});

test("管理员派单、IT 处理、员工退回与确认关闭", async ({ page, context }) => {
  const tech = await context.newPage();
  const admin = await context.newPage();
  const button = (p: Page, name: string) =>
    p.getByRole("button", { name, exact: true });
  const item = (p: Page) =>
    p.locator(".ticket-list button").filter({ hasText: "requester" });
  await login(page, "requester");
  await expect(button(page, "工单管理")).toHaveCount(0);
  await page.getByLabel("输入问题").fill("请帮我报修 VPN");
  await page.getByLabel("发送").click();
  await button(page, "确认提交").click();
  await expect(page.getByText(/已创建工单 IT-/)).toBeVisible();
  await login(admin, "manager");
  await button(admin, "工单管理").click();
  await item(admin).click();
  await login(tech, "operator");
  await button(tech, "工单管理").click();
  await item(tech).click();
  await expect(button(tech, "接单")).toBeVisible();
  await admin.bringToFront();
  await admin.getByLabel("指派给").selectOption({ label: "operator" });
  await button(admin, "确认派单").click();
  await expect(
    admin.getByText("派单给 operator", { exact: true }),
  ).toBeVisible();
  await tech.bringToFront();
  await button(tech, "接单").click();
  await expect(tech.getByRole("dialog").getByRole("alert")).toContainText(
    "工单已被更新",
  );
  await button(tech, "我的处理").click();
  await item(tech).click();
  await tech.getByLabel("处理说明").fill("检查网关");
  await button(tech, "记录进展").click();
  await expect(tech.locator(".ticket-history")).toContainText("检查网关");
  await expect(item(tech)).toContainText("处理中");
  await tech.screenshot({ path: "test-results/ticket-desk.png" });
  await tech.getByLabel("处理说明").fill("更换配置");
  await button(tech, "提交解决方案").click();
  await expect(tech.locator(".ticket-solution")).toContainText("更换配置");
  await page.bringToFront();
  await button(page, "我的工单").click();
  await item(page).click();
  await page.getByLabel("重开原因").fill("仍无法访问");
  await button(page, "重新打开").click();
  await expect(page.locator(".ticket-history")).toContainText("仍无法访问");
  await tech.bringToFront();
  await button(tech, "刷新工单").click();
  await tech.getByLabel("处理说明").fill("已恢复网关");
  await button(tech, "提交解决方案").click();
  await expect(tech.locator(".ticket-solution")).toContainText("已恢复网关");
  await page.bringToFront();
  await button(page, "刷新工单").click();
  await button(page, "确认关闭").click();
  await expect(page.locator(".ticket-detail")).toContainText("已关闭");
  await expect(item(page)).toContainText("已关闭");
  await expect(page.locator(".ticket-filters")).toContainText("已关闭 1");
  await page.screenshot({ path: "test-results/ticket-closed.png" });
  await button(page, "关闭").click();
  await button(page, "新建会话").click();
  await page.getByText("查询工单", { exact: true }).click();
  await expect(page.locator(".panel")).toContainText("已恢复网关");
  await expect(page.locator(".panel")).toContainText("已关闭");
});

test("上传图文 PDF 时显示缺失页码和图片提醒", async ({ page }) => {
  await login(page);
  await page.getByRole("button", { name: "上传知识文档" }).click();
  await page.getByLabel("选择知识文档").setInputFiles({
    name: "printer.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from(process.env.DESK_PDF!, "base64"),
  });
  await page.getByRole("button", { name: "确认上传" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("printer.pdf 已入库");
  await expect(dialog).toContainText("第 1、3 页未提取到文字");
  await expect(dialog).toContainText("第 2 页含图片");
});
