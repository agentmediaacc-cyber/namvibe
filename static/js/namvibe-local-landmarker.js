/* Same-origin MediaPipe Tasks Vision wrapper for NamVibe human verification.
 * Runtime and model paths are intentionally local; no CDN or telemetry URL is
 * used. NamVibe's challenge service, not MediaPipe, decides verification.
 */
(function (root) {
  "use strict";
  var state = { promise: null, landmarker: null, vision: null };
  var WASM_PATH = "/static/vendor/mediapipe/wasm";
  var MODEL_PATH = "/static/models/face_landmarker.task";
  var PACKAGE_PATH = "/static/vendor/mediapipe/vision_bundle.mjs";
  var CONFIG = {
    numFaces: 2,
    minFaceDetectionConfidence: 0.6,
    minFacePresenceConfidence: 0.6,
    minTrackingConfidence: 0.6,
    runningMode: "VIDEO"
  };

  function initialize() {
    if (state.promise) return state.promise;
    var active = state.promise = import(PACKAGE_PATH).then(function (visionApi) {
      return visionApi.FilesetResolver.forVisionTasks(WASM_PATH).then(function (vision) {
        state.vision = vision;
        return visionApi.FaceLandmarker.createFromOptions(vision, {
          baseOptions: { modelAssetPath: MODEL_PATH },
          runningMode: CONFIG.runningMode,
          numFaces: CONFIG.numFaces,
          minFaceDetectionConfidence: CONFIG.minFaceDetectionConfidence,
          minFacePresenceConfidence: CONFIG.minFacePresenceConfidence,
          minTrackingConfidence: CONFIG.minTrackingConfidence,
          outputFacialTransformationMatrixes: true,
          outputFaceBlendshapes: false
        });
      });
    }).then(function (landmarker) {
      if (state.promise !== active) {
        landmarker.close();
        throw new Error("Camera stopped");
      }
      state.landmarker = landmarker;
      return true;
    }).catch(function (error) {
      if (state.promise !== active) throw error;
      state.promise = null;
      state.landmarker = null;
      throw error;
    });
    return state.promise;
  }

  function analyze(video, timestamp) {
    if (!state.landmarker) throw new Error("local landmarker is not initialized");
    var result = state.landmarker.detectForVideo(video, timestamp);
    var faces = result && result.faceLandmarks ? result.faceLandmarks : [];
    var matrices = result && result.facialTransformationMatrixes
      ? result.facialTransformationMatrixes : [];
    return root.NamVibeLandmarkGeometry.normalizeFaceLandmarks(faces, matrices);
  }

  function dispose() {
    if (state.landmarker && typeof state.landmarker.close === "function") state.landmarker.close();
    state.landmarker = null;
    state.vision = null;
    state.promise = null;
  }

  root.NamVibeLocalLandmarker = {
    initialize: initialize,
    analyze: analyze,
    dispose: dispose,
    config: CONFIG,
    paths: { wasm: WASM_PATH, model: MODEL_PATH, package: PACKAGE_PATH }
  };
})(window);
