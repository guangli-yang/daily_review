"""
调度器模块
- 支持三种触发方式：poll（APScheduler 轮询）/ webhook（Flask）/ manual
- poll 模式：按配置间隔周期调用处理函数
- webhook 模式：启动 Flask HTTP 服务提供 POST 端点触发
"""
import logging
from typing import Callable

logger = logging.getLogger(__name__)


class Scheduler:
    """统一调度器，封装 poll / webhook / manual 三种模式"""

    def __init__(self, config: dict, run_fn: Callable[[], bool]):
        """
        Args:
            config: 完整配置字典
            run_fn: 执行一次评审的回调函数，返回是否成功
        """
        trigger = config.get("trigger", {})
        self.mode = trigger.get("mode", "manual")
        self.poll_interval = trigger.get("poll_interval_minutes", 60)
        self.webhook_host = trigger.get("webhook", {}).get("host", "0.0.0.0")
        self.webhook_port = trigger.get("webhook", {}).get("port", 8080)
        self.run_fn = run_fn

        logger.info(f"调度器初始化: mode={self.mode}")

    def start(self) -> None:
        """启动调度器（根据 mode 进入对应运行模式）"""
        if self.mode == "manual":
            logger.info("[调度] manual 模式: 执行一次后退出")
            self.run_fn()

        elif self.mode == "poll":
            self._start_poll()

        elif self.mode == "webhook":
            self._start_webhook()

        else:
            raise ValueError(f"未知的 trigger.mode: {self.mode}")

    def _start_poll(self) -> None:
        """启动 APScheduler 轮询"""
        try:
            from apscheduler.schedulers.background import BackgroundScheduler
        except ImportError:
            logger.error("poll 模式需要 apscheduler，请安装: pip install apscheduler")
            raise

        scheduler = BackgroundScheduler()
        scheduler.add_job(
            self.run_fn,
            "interval",
            minutes=self.poll_interval,
            id="review_poll",
            replace_existing=True,
        )
        scheduler.start()
        logger.info(f"[调度] poll 模式启动: 每 {self.poll_interval} 分钟检查一次")

        try:
            import signal
            import sys

            def _shutdown(sig, frame):
                logger.info("收到停止信号，正在关闭...")
                scheduler.shutdown(wait=False)
                sys.exit(0)

            signal.signal(signal.SIGINT, _shutdown)
            signal.signal(signal.SIGTERM, _shutdown)
        except Exception:
            pass

        # 保持进程存活
        try:
            while True:
                import time
                time.sleep(1)
        except KeyboardInterrupt:
            logger.info("手动停止")
            scheduler.shutdown(wait=False)

    def _start_webhook(self) -> None:
        """启动 Flask webhook 服务"""
        try:
            from flask import Flask, request, jsonify
        except ImportError:
            logger.error("webhook 模式需要 flask，请安装: pip install flask")
            raise

        app = Flask("review_webhook")
        log = logging.getLogger("werkzeug")
        log.setLevel(logging.WARNING)

        @app.route("/health", methods=["GET"])
        def health():
            return jsonify({"status": "ok"})

        @app.route("/review", methods=["POST"])
        def trigger_review():
            logger.info("[Webhook] 收到评审触发请求")
            try:
                success = self.run_fn()
                if success:
                    return jsonify({"status": "success", "message": "评审完成"})
                else:
                    return jsonify({"status": "error", "message": "评审过程中出现错误"}), 500
            except Exception as e:
                logger.error(f"[Webhook] 评审异常: {e}")
                return jsonify({"status": "error", "message": str(e)}), 500

        logger.info(f"[调度] webhook 模式启动: http://{self.webhook_host}:{self.webhook_port}")
        logger.info(f"       端点: POST /review, GET /health")
        app.run(host=self.webhook_host, port=self.webhook_port)
