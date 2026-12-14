//! AppFunctions metadata: from an APK's app_functions_v2.xml to the JSON
//! form gen reads. The same conversion as bridge/metadata.py and gen's
//! tools/conformance.py: a repeated element is an array, every text value
//! a string.

use serde_json::{Map, Value};

/// Elements that may repeat, and so are always arrays.
const LIST_TAGS: &[&str] = &["appfunction", "parameters", "properties", "dataTypes", "required", "enumValues", "allOf"];

pub const ASSET: &str = "assets/app_functions_v2.xml";

fn to_json(node: roxmltree::Node) -> Result<Value, String> {
    let children: Vec<_> = node.children().filter(|c| c.is_element()).collect();
    if children.is_empty() {
        let text: String = node.children().filter(|c| c.is_text()).filter_map(|c| c.text()).collect();
        return Ok(Value::String(text));
    }
    let mut out = Map::new();
    for child in children {
        let tag = child.tag_name().name();
        let value = to_json(child)?;
        if LIST_TAGS.contains(&tag) {
            match out.entry(tag).or_insert_with(|| Value::Array(Vec::new())) {
                Value::Array(items) => items.push(value),
                _ => unreachable!(),
            }
        } else if out.contains_key(tag) {
            return Err(format!("<{tag}> repeats but is not a known list"));
        } else {
            out.insert(tag.to_string(), value);
        }
    }
    Ok(Value::Object(out))
}

pub fn from_xml(text: &str) -> Result<Value, String> {
    let doc = roxmltree::Document::parse(text).map_err(|e| e.to_string())?;
    let root = doc.root_element();
    if root.tag_name().name() != "appfunctions" {
        return Err(format!("root element is <{}>, not <appfunctions>", root.tag_name().name()));
    }
    Ok(match to_json(root)? {
        v @ Value::Object(_) => v,
        _ => Value::Object(Map::new()),
    })
}

/// The metadata document of the APK at `path`, or `None` if it declares no
/// AppFunctions.
pub fn from_apk(path: &str) -> Result<Option<Value>, String> {
    match crate::apk::read_entry(path, ASSET)? {
        None => Ok(None),
        Some(bytes) => {
            let text = String::from_utf8(bytes).map_err(|_| format!("{ASSET} is not UTF-8"))?;
            from_xml(&text).map(Some)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn lists_and_leaves() {
        let doc = from_xml(
            "<appfunctions><appfunction><id>a#f</id><parameters><name>x</name></parameters>\
             <parameters><name>y</name></parameters></appfunction><appfunction><id>a#g</id>\
             <description/></appfunction></appfunctions>",
        )
        .unwrap();
        assert_eq!(
            doc,
            json!({"appfunction": [
                {"id": "a#f", "parameters": [{"name": "x"}, {"name": "y"}]},
                {"id": "a#g", "description": ""}]})
        );
    }

    #[test]
    fn rejects_repeats_and_other_roots() {
        assert!(from_xml("<appfunctions><x><id>1</id><id>2</id></x></appfunctions>").is_err());
        assert!(from_xml("<other/>").is_err());
    }
}
