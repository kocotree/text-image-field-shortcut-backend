# 飞书生图与识图平台版

新机使用 `compose.platform.yaml`，原来的 `docker-compose.yaml` 仅用于旧环境回退。新域名为 `text-image-field-shortcut.kktree.cn`。无需对外开放 5000 端口。

## 配置

- 使用平台提供的 `.env.platform`，包含 S3 访问配置及代理。不要在业务文件中覆盖平台密钥。
- `.env` 保留两家模型密钥、业务配置和告警。设置 `AUTH_SERVICE_URL=https://kocotree-skills-auth.kktree.cn`、`HTTP_TRUST_ENV=false`、`PROVIDER_TRUST_ENV=true`。模型经平台代理，认证、存储及用户图片下载直连，保留 TLS 验证。线上并发为 10，排队上限为 600 秒。
- `.env.storage` 设置 `IMAGE_STORAGE_BACKEND=s3`、`IMAGE_PUBLIC_ORIGIN=https://text-image-field-shortcut.kktree.cn`、`OSS_BUCKET_FOLDER_PREFIX=images` 及独立的 `REFERENCE_SIGNING_KEY`。首次部署时用安全随机数生成至少 32 字节的签名密钥，三个服务共用同一文件。临时目录固定为 `temp-references`，签名有效期默认 3600 秒。配置文件使用单行原值，不做 shell 展开，仅部署用户可读。
- `.release` 仅保存 `IMAGE_RELEASE`，指向已导入且通过测试的本地镜像或拉取过的不可变镜像摘要。用 `docker compose --env-file .release -f compose.platform.yaml config --quiet` 检查配置。首次部署执行 `docker compose --env-file .release -f compose.platform.yaml up -d --no-build --pull never --wait`。

## 存储与回退

生成接口保留原字段和鉴权方式。媒体服务使用独立线程池，避免模型下载参考图时占用生成接口的全部线程。结果地址具有随机标识，知道完整链接即可下载，不要把链接写入日志。参考图使用短期 HMAC 签名，请求结束后删除。清理服务每 6 小时检查一次，只处理临时目录下符合应用命名规则、已超过一天且已过期的残留对象。旧 OSS 的历史地址仍引用原桶，归档完成后仍需保留旧桶。

部署前核对当前业务请求、排队状态和上传状态。用新域名检查健康、两个字段的真实回填、登录和文件下载。必要时恢复上一份 `.release` 和 `compose.platform.yaml` 并重新执行启动命令。保留两侧图片，不重发结果未知的模型任务。
