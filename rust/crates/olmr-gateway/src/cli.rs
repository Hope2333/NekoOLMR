//! CLI 解析：`--config/--port/--host`，缺省回落 env（`--config` 优先于 env）。
//!
//! 对齐计划 P1.1 T2：`--config` 优先于 `GATEWAY_REGISTRY`；`--port` 优先于
//! `GATEWAY_PORT`（默认 8100）；`--host` 优先于 `GATEWAY_HOST`（默认 127.0.0.1）。
//! `GATEWAY_NAME`（默认 `NekoOLMR`）由 main 从 env 读取。

use std::path::PathBuf;

/// 解析后的启动配置。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Config {
    pub registry: PathBuf,
    pub host: String,
    pub port: u16,
}

pub const DEFAULT_REGISTRY: &str = "gateway/registry.json";
pub const DEFAULT_PORT: u16 = 8100;
pub const DEFAULT_HOST: &str = "127.0.0.1";
pub const DEFAULT_GATEWAY_NAME: &str = "NekoOLMR";

/// Python `os.environ.get(name, default)` 等价。
fn env_or(env: &dyn Fn(&str) -> Option<String>, name: &str, default: &str) -> String {
    env(name).unwrap_or_else(|| default.to_string())
}

fn take_value(
    args: &[String],
    i: &mut usize,
    flag: &str,
    inline: Option<String>,
) -> Result<String, String> {
    if let Some(v) = inline {
        return Ok(v);
    }
    *i += 1;
    args.get(*i)
        .cloned()
        .ok_or_else(|| format!("参数 {flag} 缺少值"))
}

impl Config {
    /// 从 argv（不含程序名）与 env 读取器构造配置。
    pub fn from_args_env(
        args: &[String],
        env: &dyn Fn(&str) -> Option<String>,
    ) -> Result<Config, String> {
        let mut config: Option<String> = None;
        let mut port: Option<String> = None;
        let mut host: Option<String> = None;

        let mut i = 0usize;
        while i < args.len() {
            let arg = &args[i];
            let (flag, inline) = match arg.split_once('=') {
                Some((f, v)) => (f, Some(v.to_string())),
                None => (arg.as_str(), None),
            };
            match flag {
                "--config" => config = Some(take_value(args, &mut i, flag, inline)?),
                "--port" => port = Some(take_value(args, &mut i, flag, inline)?),
                "--host" => host = Some(take_value(args, &mut i, flag, inline)?),
                other => return Err(format!("未知参数: {other}")),
            }
            i += 1;
        }

        let registry = PathBuf::from(match config {
            Some(c) => c,
            None => env_or(env, "GATEWAY_REGISTRY", DEFAULT_REGISTRY),
        });
        let port_raw = match port {
            Some(p) => p,
            None => env_or(env, "GATEWAY_PORT", &DEFAULT_PORT.to_string()),
        };
        let port: u16 = port_raw
            .parse()
            .map_err(|e| format!("无效端口 {port_raw:?}: {e}"))?;
        let host = match host {
            Some(h) => h,
            None => env_or(env, "GATEWAY_HOST", DEFAULT_HOST),
        };
        Ok(Config {
            registry,
            host,
            port,
        })
    }

    /// 读取真实进程参数与环境变量。
    pub fn from_process() -> Result<Config, String> {
        let args: Vec<String> = std::env::args().skip(1).collect();
        Self::from_args_env(&args, &|k| std::env::var(k).ok())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn none(_: &str) -> Option<String> {
        None
    }

    fn env_of(pairs: &[(&str, &str)]) -> impl Fn(&str) -> Option<String> {
        let map: std::collections::HashMap<String, String> = pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect();
        move |k| map.get(k).cloned()
    }

    #[test]
    fn defaults_when_no_args_or_env() {
        let cfg = Config::from_args_env(&[], &none).unwrap();
        assert_eq!(cfg.registry, PathBuf::from(DEFAULT_REGISTRY));
        assert_eq!(cfg.host, "127.0.0.1");
        assert_eq!(cfg.port, 8100);
    }

    #[test]
    fn cli_overrides_env() {
        let env = env_of(&[
            ("GATEWAY_REGISTRY", "/env/reg.json"),
            ("GATEWAY_PORT", "9000"),
            ("GATEWAY_HOST", "0.0.0.0"),
        ]);
        let args = vec![
            "--config".to_string(),
            "/cli/reg.json".to_string(),
            "--port=9001".to_string(),
            "--host".to_string(),
            "127.0.0.2".to_string(),
        ];
        let cfg = Config::from_args_env(&args, &env).unwrap();
        assert_eq!(cfg.registry, PathBuf::from("/cli/reg.json"));
        assert_eq!(cfg.port, 9001);
        assert_eq!(cfg.host, "127.0.0.2");
    }

    #[test]
    fn env_used_when_cli_absent() {
        let env = env_of(&[
            ("GATEWAY_REGISTRY", "/env/reg.json"),
            ("GATEWAY_PORT", "9000"),
            ("GATEWAY_HOST", "0.0.0.0"),
        ]);
        let cfg = Config::from_args_env(&[], &env).unwrap();
        assert_eq!(cfg.registry, PathBuf::from("/env/reg.json"));
        assert_eq!(cfg.port, 9000);
        assert_eq!(cfg.host, "0.0.0.0");
    }

    #[test]
    fn bad_port_or_unknown_flag_is_error() {
        assert!(Config::from_args_env(&["--port".into(), "abc".into()], &none).is_err());
        assert!(Config::from_args_env(&["--config".into()], &none).is_err());
        assert!(Config::from_args_env(&["--nope".into()], &none).is_err());
    }
}