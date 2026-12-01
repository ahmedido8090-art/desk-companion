// Data types for Mayoy's movement. They live here because the Arduino build
// needs types declared before the functions that use them.
#pragma once

// How far (0..1) Mayoy has moved from walking into each of the other poses
struct Shape {
  float sit, stretch, loaf;
};

// What Mayoy should be doing right now; the screen eases towards it
struct Act {
  Shape shape = {0, 0, 0};
  float x = 60;
  int facing = 1;
  float lift = 0;
  float gait = 0, stride = 0;  // steps walked, and 0 still .. 1 walking
  int breath = 0;
  int eyes = 1;  // EYES_OPEN
  float yawn = 0;
  int headDrop = 0;
};

// one part of the daytime routine
struct Step {
  int action;
  unsigned long ms;
  int from, to;  // where it starts and ends up
  int facing;
};
