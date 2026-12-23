// Ballistics of the S-meter, as in a factory radio, where the meter shows the AGC voltage on a moving-coil instrument:
// 1. the AGC voltage: follows a stronger signal quickly and falls back slowly, so the needle stays up between the
//    syllables of SSB instead of dropping in every gap,
// 2. the instrument: a needle with mass, a spring and damping. It starts and stops smoothly and swings over the value
//    by a hair (about 0.5 % of a big step).
// It counts in scale positions (0..1): what a needle really turns by. Shared by app.js and m.js (before both).
// Cost: ~8 short steps of plain arithmetic per frame, nothing while the needle rests.
const METER_ATTACK = 0.04, METER_DECAY = 0.35;    // s, time constants of the AGC voltage
const METER_W = 2 * Math.PI * 2.8;                // rad/s, own frequency of the instrument
const METER_ZETA = 0.8;                           // damping: 1 = no overshoot
const METER_STEP = 1 / 240;                       // s, longest step of the calculation

function meterBallistics(pos = 0) {
  let agc = pos, vel = 0;
  return {
    get pos() { return Math.max(0, Math.min(1, pos)); },
    /** Moves the needle dt seconds towards the target position; true while it still moves. */
    step(target, dt) {
      dt = Math.min(0.1, Math.max(0, dt));        // after a pause (hidden page) it goes on from where it was
      const n = Math.max(1, Math.ceil(dt / METER_STEP)), h = dt / n;
      const up = 1 - Math.exp(-h / METER_ATTACK), down = 1 - Math.exp(-h / METER_DECAY);
      for (let i = 0; i < n; i++) {
        agc += (target - agc) * (target > agc ? up : down);
        vel += (METER_W * METER_W * (agc - pos) - 2 * METER_ZETA * METER_W * vel) * h;
        pos += vel * h;
      }
      if (Math.abs(target - pos) < 0.0005 && Math.abs(target - agc) < 0.0005 && Math.abs(vel) < 0.005) {
        pos = agc = target;
        vel = 0;
        return false;
      }
      return true;
    },
  };
}
