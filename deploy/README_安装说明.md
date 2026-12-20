# 松果CAM 伪装机器人 v1.1.1 安装说明

适用设备：松果 CAM / MaixCAM2（系统里有 `/maixapp/apps`）。
应用安装到 `/maixapp/apps/pinecam_feishu_bot`，
运行目录（配置、依赖、日志）在 `/root/.pinecam_feishu_bot`。

## 一、安装（两种方式选一种）

### 方式 A：电脑 SSH 部署

电脑需先装好 `ssh` 和 `sshpass`，进入本目录后执行：

```bash
HOST=<板子IP> USER_=root PASS=sipeed bash deploy.sh
```

脚本会把 zip 和安装脚本传到板子 `/root`，再自动执行安装。
不写 HOST 时默认连 `192.168.2.75`。

### 方式 B：单文件安装（拷到板子执行）

只需把 `install_pinecam.sh` 一个文件拷到板子 `/root`，
不需要再传其它文件：

```bash
scp install_pinecam.sh root@<板子IP>:/root/
ssh root@<板子IP>
bash /root/install_pinecam.sh
```

脚本会自动释放安装包并完成安装。
注意：安装 Python 依赖需要板子能上网（首次几分钟），
默认源失败会自动改用阿里云镜像重试。

## 二、装完后配置飞书密钥

1. 浏览器打开 `qr.html`（在 zip / 应用目录里，可先拷到电脑或手机），
   填飞书 App ID 和 App Secret，生成二维码。
2. 在板子上扫码写入配置（把二维码对准摄像头）：

   ```bash
   python3 /maixapp/apps/pinecam_feishu_bot/provision.py
   ```

   也可以直接读图片：加 `--image qr.png`。
3. 编辑 `/root/.pinecam_feishu_bot/.env`，填写：
   - `MODEL_API_BASE`、`MODEL_API_KEY`、模型名
   - `OWNER_OPEN_ID` 可留空
4. 校验配置：

   ```bash
   BOT_BASE_DIR=/root/.pinecam_feishu_bot \
   PYTHONPATH=/root/.pinecam_feishu_bot/.deps \
   python3 /maixapp/apps/pinecam_feishu_bot/app.py --check
   ```

5. 启动：从应用列表点开「松果CAM 伪装机器人」，或执行：

   ```bash
   python3 /maixapp/apps/pinecam_feishu_bot/main.py
   ```

## 三、日志与常见问题

- 日志：`~/.pinecam_feishu_bot/logs/bot.log`
- 应用列表里没有「松果CAM 伪装机器人」：重启设备后再看。
- 依赖没装上：确认板子能上网，然后手动执行：

  ```bash
  python3 -m pip install --target /root/.pinecam_feishu_bot/.deps \
     -r /maixapp/apps/pinecam_feishu_bot/requirements.txt
  ```
