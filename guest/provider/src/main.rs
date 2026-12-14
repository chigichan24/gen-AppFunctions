//! gen-provider/1 inside the guest (gen's docs/providers.md).
//!
//! Reads one JSON request per line from the link, answers one JSON line.
//! The app behind it is a stand-in with the same metadata and behaviour as
//! gen's tools/provider_stub.py (com.example.notes), so the same checks
//! apply to both.
//!
//!   gen-guest-provider /dev/hvc0

use std::fs::OpenOptions;
use std::io::{BufRead, BufReader, Write};

use serde_json::{json, Map, Value};

const PROTOCOL: &str = "gen-provider/1";
const RETURN_VALUE: &str = "androidAppfunctionsReturnValue";

// AppFunctionException codes.
const INVALID_ARGUMENT: u32 = 1001;
const DISABLED: u32 = 1002;
const FUNCTION_NOT_FOUND: u32 = 1003;
const RESOURCE_NOT_FOUND: u32 = 1500;

const PACKAGE: &str = "com.example.notes";
const CREATE: &str = "com.example.notes.NoteFunctions#createNote";
const LIST: &str = "com.example.notes.NoteFunctions#listNotes";
const DELETE: &str = "com.example.notes.NoteFunctions#deleteNote";
const ARCHIVE: &str = "com.example.notes.NoteFunctions#archiveNotes";
const TAG: &str = "com.example.notes.NoteFunctions#tagNotes";

fn scalar(code: &str) -> Value {
    json!({"id": "unused", "type": code, "isNullable": "false"})
}

fn note_type() -> Value {
    json!({
        "id": "unused", "type": "3", "isNullable": "false",
        "objectQualifiedName": "com.example.notes.Note",
        "properties": [
            {"id": "unused", "name": "id", "dataTypeMetadata": scalar("7")},
            {"id": "unused", "name": "title", "dataTypeMetadata": scalar("8")},
        ],
        "required": ["id", "title"],
    })
}

fn param(name: &str, required: bool, description: Option<&str>, data_type: Value) -> Value {
    let mut p = json!({"id": "unused", "name": name, "isRequired": if required { "true" } else { "false" },
                       "dataTypeMetadata": data_type});
    if let Some(d) = description {
        p["description"] = json!(d);
    }
    p
}

/// The app's metadata, in the JSON form of app_functions_v2.xml.
fn document() -> Value {
    let mut tag_type = scalar("8");
    tag_type["enumValues"] = json!(["work", "home"]);
    json!({
        "appfunction": [
            {"id": CREATE, "functionId": CREATE, "enabledByDefault": "true",
             "description": "Create a note with a title.",
             "parameters": [param("title", true, Some("The note's title"), scalar("8"))],
             "response": {"id": "unused", "valueType": note_type()}},
            {"id": LIST, "functionId": LIST, "enabledByDefault": "true",
             "description": "List every note, oldest first.",
             "response": {"id": "unused", "valueType": {
                 "id": "unused", "type": "10", "isNullable": "false", "itemType": note_type()}}},
            {"id": DELETE, "functionId": DELETE, "enabledByDefault": "true",
             "description": "Delete the note with this id.",
             "parameters": [param("id", true, None, scalar("7"))],
             "response": {"id": "unused", "valueType": scalar("0")}},
            {"id": ARCHIVE, "functionId": ARCHIVE, "enabledByDefault": "false",
             "description": "Archive every note (disabled by the app).",
             "response": {"id": "unused", "valueType": scalar("0")}},
            {"id": TAG, "functionId": TAG, "enabledByDefault": "true",
             "description": "Tag notes.",
             "parameters": [
                 param("ids", true, None, json!({"id": "unused", "type": "10", "isNullable": "false",
                                                  "itemType": scalar("7")})),
                 param("tag", false, None, tag_type),
             ],
             "response": {"id": "unused", "valueType": {
                 "id": "unused", "type": "10", "isNullable": "false",
                 "itemType": {"id": "unused", "type": "11", "isNullable": "false",
                              "dataTypeReference": "com.example.notes.Note"}}}},
        ],
        "AppFunctionComponentMetadataDocument": {
            "id": "com.example.notes.NoteFunctions",
            "dataTypes": [{"id": "unused", "name": "com.example.notes.Note", "dataTypeMetadata": note_type()}],
        },
    })
}

fn error(code: u32, message: String) -> Value {
    json!({"errorCode": code, "errorMessage": message})
}

#[derive(Default)]
struct Notes {
    notes: Vec<(i64, String)>,
    next_id: i64,
}

fn keys(params: &Map<String, Value>) -> Vec<&str> {
    let mut k: Vec<&str> = params.keys().map(String::as_str).collect();
    k.sort();
    k
}

impl Notes {
    fn note(id: i64, title: &str) -> Value {
        json!({"id": id, "title": title})
    }

    fn execute(&mut self, request: &Value) -> Value {
        let package = request.get("targetPackageName");
        let function = request.get("functionIdentifier").and_then(Value::as_str).unwrap_or("");
        if package != Some(&json!(PACKAGE)) || ![CREATE, LIST, DELETE, ARCHIVE, TAG].contains(&function) {
            let p = package.map(|p| p.to_string()).unwrap_or_else(|| "None".into());
            return error(FUNCTION_NOT_FOUND, format!("{} has no {}", p.trim_matches('"'), function));
        }
        let Some(params) = request.get("parameters").and_then(Value::as_object) else {
            return error(INVALID_ARGUMENT, "parameters must be an object".into());
        };
        match function {
            ARCHIVE => error(DISABLED, "archiveNotes is disabled".into()),
            CREATE => match params.get("title").and_then(Value::as_str) {
                Some(title) if keys(params) == ["title"] => {
                    if self.next_id == 0 {
                        self.next_id = 1;
                    }
                    let id = self.next_id;
                    self.next_id += 1;
                    self.notes.push((id, title.to_string()));
                    json!({RETURN_VALUE: Self::note(id, title)})
                }
                _ => error(INVALID_ARGUMENT, "createNote takes one string, title".into()),
            },
            TAG => {
                let tag = params.get("tag").cloned().unwrap_or(json!("work"));
                let ok_tag = tag == json!("work") || tag == json!("home");
                let extra = params.keys().any(|k| k != "ids" && k != "tag");
                match params.get("ids").and_then(Value::as_array) {
                    Some(ids) if ok_tag && !extra => {
                        let tagged: Vec<Value> = self
                            .notes
                            .iter()
                            .filter(|(id, _)| ids.iter().any(|v| v.as_i64() == Some(*id) && !v.is_f64()))
                            .map(|(id, title)| json!({"id": id, "title": title, "tag": tag}))
                            .collect();
                        json!({RETURN_VALUE: tagged})
                    }
                    _ => error(INVALID_ARGUMENT, "tagNotes takes ids, a list of integers, and an optional tag".into()),
                }
            }
            LIST => {
                if !params.is_empty() {
                    return error(INVALID_ARGUMENT, "listNotes takes no parameters".into());
                }
                let all: Vec<Value> = self.notes.iter().map(|(id, t)| Self::note(*id, t)).collect();
                json!({RETURN_VALUE: all})
            }
            _ => match params.get("id") {
                Some(Value::Number(n)) if n.is_i64() && keys(params) == ["id"] => {
                    let id = n.as_i64().unwrap();
                    let before = self.notes.len();
                    self.notes.retain(|(n, _)| *n != id);
                    if self.notes.len() == before {
                        error(RESOURCE_NOT_FOUND, format!("no note {id}"))
                    } else {
                        json!({RETURN_VALUE: null})
                    }
                }
                _ => error(INVALID_ARGUMENT, "deleteNote takes one integer, id".into()),
            },
        }
    }

    fn answer(&mut self, request: &Value) -> Value {
        match request.get("type").and_then(Value::as_str) {
            Some("hello") => json!({"type": "hello", "protocol": PROTOCOL, "provider": "guest"}),
            Some("list") => json!({"type": "list", "packages": [{"packageName": PACKAGE, "document": document()}]}),
            Some("execute") => {
                let req = request.get("request").cloned().unwrap_or(json!({}));
                json!({"type": "execute", "response": self.execute(&req)})
            }
            other => json!({"type": "error", "error": format!("unknown request type {}",
                                                                other.map_or("None".into(), |o| format!("'{o}'")))}),
        }
    }
}

/// The link is a terminal in the guest (a hvc tty): make it carry bytes
/// unchanged, with no echo, and drop whatever arrived before.
fn raw(link: &std::fs::File) {
    use std::os::fd::AsRawFd;
    let fd = link.as_raw_fd();
    // SAFETY: termios calls on an open descriptor, with a zeroed struct
    // that tcgetattr fills in.
    unsafe {
        let mut t: libc::termios = std::mem::zeroed();
        if libc::tcgetattr(fd, &mut t) == 0 {
            libc::cfmakeraw(&mut t);
            libc::tcsetattr(fd, libc::TCSANOW, &t);
            libc::tcflush(fd, libc::TCIFLUSH);
        }
    }
}

fn main() {
    let path = std::env::args().nth(1).unwrap_or_else(|| "/dev/hvc0".into());
    let link = OpenOptions::new().read(true).write(true).open(&path).unwrap_or_else(|e| {
        eprintln!("gen-guest-provider: {path}: {e}");
        std::process::exit(1)
    });
    raw(&link);
    eprintln!("gen-guest-provider: serving {PROTOCOL} on {path}");
    let mut out = link.try_clone().expect("the link");
    let mut app = Notes::default();
    for line in BufReader::new(link).lines() {
        let Ok(line) = line else { break };
        let Ok(request) = serde_json::from_str::<Value>(&line) else {
            continue; // not a request; gen never sends these
        };
        let mut reply = app.answer(&request);
        reply["id"] = request.get("id").cloned().unwrap_or(Value::Null);
        let mut text = reply.to_string();
        text.push('\n');
        if out.write_all(text.as_bytes()).is_err() {
            break;
        }
    }
}
