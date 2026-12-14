//! The Android side: which apps are installed, and running their
//! AppFunctions with the platform's shell command, as the host bridge does
//! over adb (bridge/android.py, whose output parsing this follows).

use std::collections::HashMap;
use std::process::Command;

use serde_json::{json, Map, Value};

pub const RETURN_VALUE: &str = "androidAppfunctionsReturnValue";

/// Every installed package with the path of its base APK
/// (`pm list packages -f`: `package:/path/base.apk=name`).
pub fn installed() -> Result<Vec<(String, String)>, String> {
    let out = run("pm", &["list", "packages", "-f"])?.1;
    Ok(out
        .lines()
        .filter_map(|l| l.strip_prefix("package:"))
        .filter_map(|l| l.trim().rsplit_once('='))
        .map(|(path, name)| (name.to_string(), path.to_string()))
        .collect())
}

/// Run a command; its exit status and everything it printed.
fn run(program: &str, args: &[&str]) -> Result<(bool, String), String> {
    let out = Command::new(program).args(args).output().map_err(|e| format!("{program}: {e}"))?;
    let mut text = String::from_utf8_lossy(&out.stdout).into_owned();
    text.push_str(&String::from_utf8_lossy(&out.stderr));
    Ok((out.status.success(), text))
}

/// How long the platform waits for the app (`--timeout-duration`): under
/// gen's 120 s deadline for a guest provider, since an app's first call on
/// an emulated CPU can take a minute.
const TIMEOUT_SECONDS: &str = "110";

/// The user in the foreground (`am get-current-user`), or user 0. Without
/// `--user`, execute-app-function run from init (as root, not from adb)
/// fails with "User is not unlocked" even once that user is unlocked.
fn current_user() -> String {
    run("am", &["get-current-user"])
        .ok()
        .filter(|(ok, _)| *ok)
        .and_then(|(_, out)| out.trim().parse::<u32>().ok())
        .unwrap_or(0)
        .to_string()
}

/// Run one AppFunction; an ExecuteAppFunctionResponse or an
/// AppFunctionException as gen-provider/1 expects. `document` is the app's
/// metadata, which says how to unwrap the result.
pub fn execute(package: &str, function: &str, parameters: &Value, document: &Value) -> Result<Value, String> {
    let params = parameters.to_string();
    let user = current_user();
    let (ok, out) = run(
        "cmd",
        &[
            "app_function",
            "execute-app-function",
            "--package",
            package,
            "--function",
            function,
            "--parameters",
            &params,
            "--user",
            &user,
            "--timeout-duration",
            TIMEOUT_SECONDS,
        ],
    )?;
    if !ok && error(&out).is_none() {
        return Err(format!("execute-app-function failed: {}", head(&out)));
    }
    let response = document["appfunction"]
        .as_array()
        .and_then(|fs| fs.iter().find(|f| f["id"] == function))
        .map(|f| &f["response"]["valueType"]);
    parse_output(&out, response, document.get("AppFunctionComponentMetadataDocument"))
}

fn head(text: &str) -> String {
    text.trim().chars().take(200).collect()
}

/// The message and code of a failed call:
///   Error executing app function: android.app.appfunctions.AppFunctionException: no note 1 (code 1500). See logcat ...
fn error(out: &str) -> Option<(String, i64)> {
    let rest = &out[out.find("Error executing app function:")? + "Error executing app function:".len()..];
    let rest = rest.trim_start();
    let rest = rest.strip_prefix("android.app.appfunctions.AppFunctionException:").unwrap_or(rest);
    let at = rest.find("(code ")?;
    let digits: String = rest[at + 6..].chars().take_while(|c| *c == '-' || c.is_ascii_digit()).collect();
    if !rest[at + 6 + digits.len()..].starts_with(')') {
        return None;
    }
    Some((rest[..at].trim().to_string(), digits.parse().ok()?))
}

/// Read what `cmd app_function execute-app-function` printed: the result
/// GenericDocument as JSON, every property an array, unwrapped by the
/// function's response type into plain values.
pub fn parse_output(out: &str, response: Option<&Value>, components: Option<&Value>) -> Result<Value, String> {
    if let Some((message, code)) = error(out) {
        return Ok(json!({"errorCode": code, "errorMessage": message}));
    }
    let text = out.trim();
    let start = text.find('{').ok_or_else(|| format!("no result in the output: {}", head(text)))?;
    let doc: Value =
        serde_json::from_str(&text[start..]).map_err(|e| format!("the result is not JSON ({e}): {}", head(text)))?;
    let Value::Object(doc) = doc else { return Err(format!("the result is not a document: {}", head(text))) };
    let Some(value) = doc.get(RETURN_VALUE) else { return Ok(json!({RETURN_VALUE: null})) };
    let mut types = HashMap::new();
    for d in components.and_then(|c| c["dataTypes"].as_array()).into_iter().flatten() {
        if let Some(name) = d["name"].as_str() {
            types.insert(name.to_string(), d["dataTypeMetadata"].clone());
        }
    }
    Ok(json!({RETURN_VALUE: Unwrap { types }.field(value, response)}))
}

const ARRAY: &str = "10";
const REFERENCE: &str = "11";

/// A GenericDocument's arrays to plain values, by AppFunction data types.
/// Where there is no type to go by, a one-element array is its element.
struct Unwrap {
    types: HashMap<String, Value>,
}

impl Unwrap {
    fn field(&self, values: &Value, dtype: Option<&Value>) -> Value {
        let Value::Array(values) = values else { return self.value(values, dtype) };
        if let Some(t) = dtype.filter(|t| t["type"] == ARRAY) {
            return Value::Array(values.iter().map(|v| self.value(v, t.get("itemType"))).collect());
        }
        if dtype.is_some() || values.len() <= 1 {
            return values.first().map_or(Value::Null, |v| self.value(v, dtype));
        }
        Value::Array(values.iter().map(|v| self.value(v, None)).collect())
    }

    fn value(&self, v: &Value, dtype: Option<&Value>) -> Value {
        let dtype = self.resolve(dtype);
        let Value::Object(v) = v else { return v.clone() };
        let props = dtype.map(|t| self.properties(t));
        let mut out = Map::new();
        for (k, x) in v {
            out.insert(k.clone(), self.field(x, props.as_ref().and_then(|p| p.get(k.as_str()).copied())));
        }
        Value::Object(out)
    }

    fn resolve<'a>(&'a self, mut dtype: Option<&'a Value>) -> Option<&'a Value> {
        let mut seen = Vec::new();
        while let Some(t) = dtype.filter(|t| t["type"] == REFERENCE) {
            let name = t["dataTypeReference"].as_str().unwrap_or("");
            if seen.contains(&name) {
                return None;
            }
            seen.push(name);
            dtype = self.types.get(name);
        }
        dtype
    }

    fn properties<'a>(&'a self, dtype: &'a Value) -> HashMap<&'a str, &'a Value> {
        let mut out = HashMap::new();
        for p in dtype["properties"].as_array().into_iter().flatten() {
            if let Some(name) = p["name"].as_str() {
                out.insert(name, &p["dataTypeMetadata"]);
            }
        }
        for part in dtype["allOf"].as_array().into_iter().flatten() {
            if let Some(part) = self.resolve(Some(part)) {
                out.extend(self.properties(part));
            }
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn note() -> Value {
        json!({"type": "3", "properties": [
            {"name": "id", "dataTypeMetadata": {"type": "7"}},
            {"name": "tags", "dataTypeMetadata": {"type": "10", "itemType": {"type": "8"}}}]})
    }

    #[test]
    fn errors_carry_code_and_message() {
        let out = "Error executing app function: android.app.appfunctions.AppFunctionException: no note 1 (code 1500). See logcat for more details.";
        assert_eq!(parse_output(out, None, None).unwrap(), json!({"errorCode": 1500, "errorMessage": "no note 1"}));
    }

    #[test]
    fn unwraps_by_type() {
        let out = r#"Function return: {"androidAppfunctionsReturnValue": [{"id": [1], "tags": ["a"]}]}"#;
        let got = parse_output(out, Some(&note()), None).unwrap();
        assert_eq!(got, json!({RETURN_VALUE: {"id": 1, "tags": ["a"]}}));
    }

    #[test]
    fn unwraps_references_and_lists() {
        let list = json!({"type": "10", "itemType": {"type": "11", "dataTypeReference": "N"}});
        let components = json!({"dataTypes": [{"name": "N", "dataTypeMetadata": note()}]});
        let out = r#"{"androidAppfunctionsReturnValue": [{"id": [1], "tags": []}, {"id": [2], "tags": ["x", "y"]}]}"#;
        let got = parse_output(out, Some(&list), Some(&components)).unwrap();
        assert_eq!(got, json!({RETURN_VALUE: [{"id": 1, "tags": []}, {"id": 2, "tags": ["x", "y"]}]}));
    }

    #[test]
    fn nothing_returned_and_garbage() {
        assert_eq!(parse_output("{}", None, None).unwrap(), json!({RETURN_VALUE: null}));
        assert!(parse_output("Killed", None, None).is_err());
    }
}
