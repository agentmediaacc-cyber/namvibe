/* Pure, local geometry normalization for NamVibe's Face Landmarker wrapper.
 * No landmarks leave the browser. The output is reduced to bounded pose and
 * quality measurements for the server challenge protocol.
 */
(function (root) {
  "use strict";
  var LEFT_EYE = [33, 133], RIGHT_EYE = [263, 362], NOSE = 1;
  var LEFT_CHEEK = 234, RIGHT_CHEEK = 454;
  var MIN_FACE_WIDTH = 0.22, MAX_FACE_WIDTH = 0.86;
  var YAW_THRESHOLD = 0.22, CENTER_THRESHOLD = 0.14;
  function finitePoint(point) { return point && Number.isFinite(point.x) && Number.isFinite(point.y); }
  function average(points) { return { x: points.reduce(function (s, p) { return s + p.x; }, 0) / points.length, y: points.reduce(function (s, p) { return s + p.y; }, 0) / points.length }; }
  function clamp(value, low, high) { return Math.max(low, Math.min(high, value)); }
  function sign(value) { return value < 0 ? -1 : 1; }
  function yawDirection(yaw, threshold) {
    threshold = threshold || YAW_THRESHOLD;
    if (yaw <= -threshold) return "LEFT";
    if (yaw >= threshold) return "RIGHT";
    return "CENTER";
  }
  function empty(faceCount) {
    return { faceCount: faceCount || 0, centered: false, faceSizeRatio: 0, yaw: 0,
      yawDirection: "UNKNOWN", leftEyeVisible: false, rightEyeVisible: false,
      landmarksPresent: false, confidence: 0, metrics: null };
  }
  function normalizeFaceLandmarks(faces, transformationMatrices) {
    faces = Array.isArray(faces) ? faces : [];
    if (faces.length !== 1) return empty(faces.length);
    var landmarks = faces[0] || [], all = landmarks.filter(finitePoint);
    if (!all.length) return empty(1);
    var minX = Math.min.apply(null, all.map(function (p) { return p.x; }));
    var maxX = Math.max.apply(null, all.map(function (p) { return p.x; }));
    var minY = Math.min.apply(null, all.map(function (p) { return p.y; }));
    var maxY = Math.max.apply(null, all.map(function (p) { return p.y; }));
    var width = maxX - minX, height = maxY - minY;
    var centerX = (minX + maxX) / 2, centerY = (minY + maxY) / 2;
    var leftEye = LEFT_EYE.map(function (i) { return landmarks[i]; }).filter(finitePoint);
    var rightEye = RIGHT_EYE.map(function (i) { return landmarks[i]; }).filter(finitePoint);
    var nose = landmarks[NOSE], leftCheek = landmarks[LEFT_CHEEK], rightCheek = landmarks[RIGHT_CHEEK];
    var eyesUsable = leftEye.length === 2 && rightEye.length === 2 && finitePoint(nose);
    var metrics = null, yaw = 0;
    if (eyesUsable) {
      var left = average(leftEye), right = average(rightEye), eyeMid = average([left, right]);
      var eyeDistance = Math.max(0.001, Math.abs(right.x - left.x));
      var leftEyeWidth = Math.abs(leftEye[1].x - leftEye[0].x);
      var rightEyeWidth = Math.abs(rightEye[1].x - rightEye[0].x);
      var cheekSpan = finitePoint(leftCheek) && finitePoint(rightCheek) ? Math.max(0.001, Math.abs(rightCheek.x - leftCheek.x)) : width;
      var cheekAsymmetry = finitePoint(leftCheek) && finitePoint(rightCheek)
        ? ((nose.x - leftCheek.x) - (rightCheek.x - nose.x)) / cheekSpan : 0;
      /* Image coordinates: positive is image-right in NamVibe's convention. */
      yaw = (nose.x - eyeMid.x) / eyeDistance;
      metrics = {
        noseOffset: yaw,
        eyeAsymmetry: (leftEyeWidth - rightEyeWidth) / Math.max(0.001, leftEyeWidth + rightEyeWidth),
        cheekAsymmetry: cheekAsymmetry, cheekSpanRatio: cheekSpan / Math.max(0.001, width), eyeDistance: eyeDistance,
        faceWidth: width, faceHeight: height, centerX: centerX, centerY: centerY
      };
    }
    var confidence = Math.min.apply(null, all.map(function (p) { return Number.isFinite(p.presence) ? p.presence : 1; }));
    var enough = width >= MIN_FACE_WIDTH && width <= MAX_FACE_WIDTH;
    var centered = enough && centerX >= 0.35 && centerX <= 0.65 && centerY >= 0.25 && centerY <= 0.75;
    return { faceCount: 1, centered: centered, faceSizeRatio: width, yaw: clamp(yaw, -2, 2),
      yawDirection: eyesUsable ? yawDirection(yaw) : "UNKNOWN", leftEyeVisible: leftEye.length === 2,
      rightEyeVisible: rightEye.length === 2, landmarksPresent: eyesUsable && all.length >= 100,
      confidence: confidence, metrics: metrics,
      transformationMatrixAvailable: Array.isArray(transformationMatrices) && transformationMatrices.length === 1 };
  }
  function compareToBaseline(current, baseline) {
    if (!current || !baseline || !current.metrics || !baseline.metrics || current.faceCount !== 1) {
      return { direction: "UNKNOWN", deltaYaw: 0, supportingSignals: 0, continuity: false, progress: 0 };
    }
    var deltaYaw = clamp(current.yaw - baseline.yaw, -2, 2);
    var noseDelta = current.metrics.noseOffset - baseline.metrics.noseOffset;
    var eyeDelta = current.metrics.eyeAsymmetry - baseline.metrics.eyeAsymmetry;
    var cheekDelta = current.metrics.cheekSpanRatio - baseline.metrics.cheekSpanRatio;
    var faceScale = current.metrics.faceWidth / Math.max(0.001, baseline.metrics.faceWidth);
    var continuity = current.centered !== false && faceScale >= 0.72 && faceScale <= 1.35;
    var supportingSignals = 0;
    if (Math.abs(noseDelta) >= 0.035 && sign(noseDelta) === sign(deltaYaw)) supportingSignals++;
    if (Math.abs(eyeDelta) >= 0.025) supportingSignals++;
    if (Math.abs(cheekDelta) >= 0.035) supportingSignals++;
    return { direction: yawDirection(deltaYaw), deltaYaw: deltaYaw,
      noseDelta: clamp(noseDelta, -1, 1), eyeAsymmetryDelta: clamp(eyeDelta, -1, 1),
      cheekAsymmetryDelta: clamp(cheekDelta, -1, 1), supportingSignals: Math.min(3, supportingSignals),
      continuity: continuity, progress: clamp(Math.abs(deltaYaw) / YAW_THRESHOLD, 0, 1.5) };
  }
  root.NamVibeLandmarkGeometry = { normalizeFaceLandmarks: normalizeFaceLandmarks,
    compareToBaseline: compareToBaseline, yawDirection: yawDirection,
    thresholds: { minFaceWidth: MIN_FACE_WIDTH, maxFaceWidth: MAX_FACE_WIDTH, yaw: YAW_THRESHOLD, center: CENTER_THRESHOLD } };
})(window);
