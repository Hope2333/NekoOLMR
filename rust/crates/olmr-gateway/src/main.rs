//! olmr-gateway 二进制入口（P1.1 T2）。
//!
//! CLI：`--config <path> --port <u16> --host <addr>`；缺省回落 env
//! `GATEWAY_REGISTRY` / `GATEWAY_PORT`(8100) / `GATEWAY_HOST`(127.0.0.1)。
//! registry 加载失败 → stderr 打错误并 exit 2。

use olmr_gateway::cli::Config;
use olmr_gateway::{build_router, gateway_name_from_env, AppState};
use olmr_registry::RegistryStore;

async fn shutdown_signal() {
    let ctrl_c = async {
        let _ = tokio::signal::ctrl_c().await;
    };
    #[cfg(unix)]
    let terminate = async {
        match tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
            Ok(mut sig) => {
                sig.recv().await;
            }
            Err(_) => std::future::pending::<()>().await,
        }
    };
    #[cfg(not(unix))]
    let terminate = std::future::pending::<()>();

    tokio::select! {
        _ = ctrl_c => {},
        _ = terminate => {},
    }
}

#[tokio::main]
async fn main() {
    let cfg = match Config::from_process() {
        Ok(c) => c,
        Err(e) => {
            eprintln!("olmr-gateway: 参数错误: {e}");
            std::process::exit(2);
        }
    };

    let store = match RegistryStore::new(&cfg.registry) {
        Ok(s) => s,
        Err(e) => {
            eprintln!(
                "olmr-gateway: 加载 registry 失败（{}）: {e}",
                cfg.registry.display()
            );
            std::process::exit(2);
        }
    };

    let gateway_name = gateway_name_from_env();
    let state = AppState::new(store, gateway_name);
    let app = build_router(state);

    let addr = format!("{}:{}", cfg.host, cfg.port);
    let listener = match tokio::net::TcpListener::bind(&addr).await {
        Ok(l) => l,
        Err(e) => {
            eprintln!("olmr-gateway: 绑定 {addr} 失败: {e}");
            std::process::exit(2);
        }
    };
    eprintln!(
        "olmr-gateway: listening on http://{addr} (registry={})",
        cfg.registry.display()
    );
    if let Err(e) = axum::serve(listener, app)
        .with_graceful_shutdown(shutdown_signal())
        .await
    {
        eprintln!("olmr-gateway: 服务异常退出: {e}");
        std::process::exit(1);
    }
}