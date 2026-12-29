//! The two actors share the same clock. Motion curves and model limits stay in the renderer.
use serde::Serialize;

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Audition {
    pub speak_ms: u32,
    pub interrupt_ms: u32,
    pub wave_ms: u32,
    pub rest_ms: u32,
    pub duration_ms: u32,
}

impl Audition {
    pub fn welcome() -> Self {
        // Silent rehearsal of the four actions in the model-import flow.
        Self {
            speak_ms: 1050,
            interrupt_ms: 2650,
            wave_ms: 3550,
            rest_ms: 5900,
            duration_ms: 6700,
        }
    }
}
