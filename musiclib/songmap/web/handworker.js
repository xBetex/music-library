// Finds your hands in the pictures of the camera, apart from the page, so that what you see never stutters for it. The pictures
// are looked at here and thrown away: only where the hands are goes on. The library (MediaPipe, by Google) would like to report
// how it is used; musiclib's server forbids this page every connection but the one to itself.
import { FilesetResolver, HandLandmarker } from './hands/vision_bundle.mjs';

const WRIST = 0, KNUCKLE = 9, TIPS = [4, 8, 12, 16, 20];
const FIST = 1.05, FLAT = 1.75;                     // how far the fingertips are from the wrist, in palms
const HERE = new URL('hands', import.meta.url).href;   // whole addresses: the library reads short ones from its own place
let finder = null, last = 0;

async function start() {
  const files = await FilesetResolver.forVisionTasks(HERE, true);
  const options = delegate => ({ baseOptions: { modelAssetPath: `${HERE}/hand_landmarker.task`, delegate }, runningMode: 'VIDEO', numHands: 2,
                                 minHandDetectionConfidence: 0.6, minTrackingConfidence: 0.5 });
  try {
    finder = await HandLandmarker.createFromOptions(files, options('GPU'));
  } catch {
    finder = await HandLandmarker.createFromOptions(files, options('CPU'));
  }
}

// x and y are the middle of the palm, tips the fingertips, from -1 to 1 with up being 1 and mirrored, as you see yourself.
// open is 0 for a fist and 1 for a flat hand.
export function handOf(points, aspect) {
  const far = (a, b) => Math.hypot((points[a].x - points[b].x) * aspect, points[a].y - points[b].y);
  const seen = (x, y) => [1 - 2 * x, 1 - 2 * y];
  const palm = Math.max(far(WRIST, KNUCKLE), 1e-4), reach = TIPS.slice(1).reduce((sum, tip) => sum + far(tip, WRIST), 0) / 4 / palm;
  const [x, y] = seen((points[WRIST].x + points[KNUCKLE].x) / 2, (points[WRIST].y + points[KNUCKLE].y) / 2);
  return { x, y, open: Math.min(1, Math.max(0, (reach - FIST) / (FLAT - FIST))), tips: TIPS.map(tip => seen(points[tip].x, points[tip].y)) };
}

onmessage = async ({ data }) => {
  try {
    if (data.start) {
      await start();
      postMessage({ ready: true });
      return;
    }
    const { picture } = data, aspect = picture.width / picture.height;
    last = Math.max(last + 1, data.at);              // it wants every picture to be later than the one before
    const found = finder.detectForVideo(picture, last), hands = {};
    picture.close();
    found.landmarks.forEach((points, i) => {
      let name = found.handedness[i]?.[0]?.categoryName?.[0] ?? 'R';
      while (hands[name]) name += '2';               // it can take both for the same one
      hands[name] = handOf(points, aspect);
    });
    postMessage({ hands });
  } catch (e) {
    postMessage({ broken: String(e?.message ?? e) });
  }
};
