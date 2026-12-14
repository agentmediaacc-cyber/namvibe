/* Deliberately unavailable until NamVibe evaluates and vendors a licensed,
 * locally hosted accessory classifier. Face Landmarker geometry is not an
 * accessory detector and must never be presented as one.
 */
(function (root) {
  "use strict";
  root.NamVibeAccessoryDetector = {
    available: false,
    initialize: function () { return Promise.resolve(false); },
    analyze: function () {
      return { available: false, clearFaceConfidence: null,
        sunglassesConfidence: null, hatConfidence: null, faceCoveringConfidence: null };
    },
    dispose: function () {}
  };
})(window);
