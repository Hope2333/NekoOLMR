//! `/GP/` 镜像中间件（P1.3 T2；对齐 `gateway/gp_scope.py`）。
//!
//! - `GET /GP` → 307 `location: /GP/v1/models`（空体）；
//! - `/GP/...` → 去掉 `/GP` 前缀改写 Uri（保留 query），并插入 `GpScope(true)`；
//! - 其余路径 → 插入 `GpScope(false)`，原样转发。

use axum::body::Body;
use axum::extract::Request;
use axum::http::{header, StatusCode, Uri};
use axum::middleware::Next;
use axum::response::Response;

/// 本次请求是否经由 `/GP` 镜像进入。
#[derive(Clone, Copy, Debug, Default)]
pub struct GpScope(pub bool);

pub async fn gp_middleware(mut req: Request, next: Next) -> Response {
    let path = req.uri().path().to_string();
    if path == "/GP" {
        return Response::builder()
            .status(StatusCode::TEMPORARY_REDIRECT)
            .header(header::LOCATION, "/GP/v1/models")
            .header(header::CONTENT_LENGTH, "0")
            .body(Body::empty())
            .expect("静态 307 响应构造不会失败");
    }
    if let Some(rest) = path.strip_prefix("/GP/") {
        let new_path = format!("/{rest}");
        let query = req.uri().query().map(|q| format!("?{q}")).unwrap_or_default();
        let new_uri: Uri = format!("{new_path}{query}")
            .parse()
            .expect("合法路径可解析为 Uri");
        *req.uri_mut() = new_uri;
        req.extensions_mut().insert(GpScope(true));
    } else {
        req.extensions_mut().insert(GpScope(false));
    }
    next.run(req).await
}