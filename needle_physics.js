// Needle physics for every GUI: a damped spring with a kick on each new target and a bounce off each peg.
// Change the feel here and nowhere else. (Ported from meter-needle's Meter.jsx.)
const NeedlePhysics = (() => {
  // Tuned per 60 Hz frame on a 270-degree dial. Each page maps 0 .. SPAN onto its own dial.
  //   SPAN: travel between the pegs        SPRING: pull toward the target
  //   DAMPING: velocity kept each step     BOUNCE: velocity kept off a peg
  //   KICK: impulse per unit of change     KICK_RAMP, KICK_MAX: bigger changes kick more, up to this multiple
  //   STEP: fixed time step, ms            MAX_CATCHUP: most time made up after a stall, ms
  const claude = {
    SPAN: 270,      SPRING: 13 / 400,   DAMPING: 357 / 400,
    BOUNCE: 2 / 3,  KICK: 1 / 8,        KICK_RAMP: 1 / 80,
    KICK_MAX: 2,    STEP: 1_000 / 60,    MAX_CATCHUP: 250
  };

  // Fitted to Perry Scott's sine tests of a real e-meter (see source material in ./perry_scott).
  // Divisions of swing: 21 at 0.07 Hz, 34 at 1.5 Hz, 9.5 at 2.1 Hz). Assumes 45 divisions across 
  // the dial, 20 samples a second and no smoothing before the needle.
  const perry_scott = { ...claude, SPRING: 47 / 5_000, DAMPING: 93 / 100, KICK: 11 / 50 };

  const params = perry_scott;            // <- the set every GUI uses

  // pegs: false for something with no stops (the drum meter)
  function spring({ pegs = true } = {}) {
    return {
      pos: 0, vel: 0, target: 0,
      // k: dial units per unit of pos, so that other units kick the same
      aim(next, k = 1) {
        if (next === this.target) return;
        this.target = next;
        const d = next - this.pos;
        this.vel += d * params.KICK * Math.min(Math.abs(d * k) * params.KICK_RAMP, params.KICK_MAX);
      },
      settle(x) { this.pos = this.target = x; this.vel = 0; },
      step() {
        this.vel = (this.vel + (this.target - this.pos) * params.SPRING) * params.DAMPING;
        this.pos += this.vel;
        if (!pegs) return;
        if (this.pos < 0) { this.pos = 0; this.vel = Math.abs(this.vel) * params.BOUNCE; }
        else if (this.pos > params.SPAN) { this.pos = params.SPAN; this.vel = -Math.abs(this.vel) * params.BOUNCE; }
      }
    };
  }

  // returns a function: given a requestAnimationFrame time, how many steps are due
  function clock() {
    let then = performance.now(), owed = 0;
    return now => {
      owed = Math.min(owed + Math.max(now - then, 0), params.MAX_CATCHUP);
      then = now;
      const steps = Math.floor(owed / params.STEP);
      owed -= steps * params.STEP;
      return steps;
    };
  }

  return { SPAN: params.SPAN, spring, clock, params, claude, perry_scott };
})();
