; GNM native numeric forms. The Lispect emitter lowers these to a shared
; CPU library. Python owns the buffers and hands in the checked rig.

(fn f64 dot3 ((in64 a) (in64 b))
  (return (+ (* (at a 0) (at b 0)) (* (at a 1) (at b 1)) (* (at a 2) (at b 2)))))

(fn f64 row_column ((in64 a) (in64 b) (i64 column))
  (return (+ (* (at a 0) (at b column))
             (* (at a 1) (at b (+ 3 column)))
             (* (at a 2) (at b (+ 6 column))))))

(fn void matmul3 ((in64 a) (in64 b) (out64 out))
  (for row 0 3
    (for column 0 3
      (set (at out (+ (* row 3) column))
           (row_column (+ a (* row 3)) b column)))))

(fn void axis_angle ((in64 vector) (out64 output))
  (var f64 theta (sqrt (fmax (dot3 vector vector) 0.00000001)))
  (var f64 x (/ (at vector 0) theta))
  (var f64 y (/ (at vector 1) theta))
  (var f64 z (/ (at vector 2) theta))
  (var f64 sine (sin theta))
  ; 2 sin²(theta / 2) avoids cancellation at small angles.
  (var f64 half_sine (sin (* 0.5 theta)))
  (var f64 scale (* 2.0 half_sine half_sine))
  (set (at output 0) (- 1.0 (* scale (+ (* y y) (* z z)))))
  (set (at output 1) (- (* scale x y) (* sine z)))
  (set (at output 2) (+ (* scale x z) (* sine y)))
  (set (at output 3) (+ (* scale y x) (* sine z)))
  (set (at output 4) (- 1.0 (* scale (+ (* x x) (* z z)))))
  (set (at output 5) (- (* scale y z) (* sine x)))
  (set (at output 6) (- (* scale z x) (* sine y)))
  (set (at output 7) (+ (* scale z y) (* sine x)))
  (set (at output 8) (- 1.0 (* scale (+ (* x x) (* y y))))))

(fn f64 twist_angle ((in64 rotation) (in64 axis))
  (var f64 half_squared (* 0.25 (dot3 rotation rotation)))
  (var f64 half (sqrt (select (le half_squared 0.00001) 1.0 half_squared)))
  (var f64 real (select (le half_squared 0.00001)
                       (- 1.0 (* half_squared (- 0.5 (/ half_squared 24.0))))
                       (cos half)))
  (var f64 scale (select (le half_squared 0.00001)
                        (* 0.5 (- 1.0 (* half_squared (- (/ 1.0 6.0) (/ half_squared 120.0)))))
                        (/ (* 0.5 (sin half)) half)))
  (return (* 2.0 (atan2 (* scale (dot3 rotation axis)) real))))

(export void gnm_cpu_pose ((i64 controls) (i64 deformation) (i64 bone_aligned)
  (in64 joints) (in64 rotations) (in64 translation) (in64 orientations)
  (index parents) (index follows) (index drivers) (index routes) (in64 fractions)
  (out64 angles) (out64 world) (out64 positions) (out64 features) (out64 affine))
  (array f64 local 9)
  (array f64 relative 3)
  (array f64 axis 3)
  (array f64 extra 9)
  (array f64 driven 9)
  (for joint 0 controls
    (var i64 joint3 (* joint 3))
    (var i64 joint9 (* joint 9))
    (for row 0 3
      (set (at angles (+ joint3 row))
        (select bone_aligned
          (dot3 (+ orientations joint9 (* row 3)) (+ rotations joint3))
          (at rotations (+ joint3 row)))))
    (axis_angle (+ angles joint3) local)
    (for row 0 3
      (for col 0 3
        (var i64 lane (+ (* row 3) col))
        (set (at features (+ joint9 lane)) (- (at local lane) (eq row col)))))
    (when (eq joint 0)
      (for lane 0 9 (set (at world lane) (at local lane)))
      (for row 0 3 (set (at positions row) (+ (at joints row) (at translation row)))))
    (when (gt joint 0)
      (var i64 parent (at parents joint))
      (var i64 parent3 (* parent 3))
      (var i64 parent9 (* parent 9))
      (matmul3 (+ world parent9) local (+ world joint9))
      (for row 0 3
        (set (at relative row) (- (at joints (+ joint3 row)) (at joints (+ parent3 row)))))
      (for row 0 3
        (set (at positions (+ joint3 row))
          (+ (at positions (+ parent3 row)) (dot3 (+ world parent9 (* row 3)) relative))))))
  (for joint 0 deformation
    (var i64 follow (at follows joint))
    (var i64 route (at routes joint))
    (var i64 joint3 (* follow 3))
    (var i64 joint9 (* follow 9))
    (when (gt route 0)
      (for row 0 3 (set (at axis row) (at orientations (+ joint9 (* row 3) 2))))
      (var f64 scale (- (at fractions joint) (eq route 1)))
      (var f64 angle (* scale (twist_angle (+ angles (* (at drivers joint) 3)) axis)))
      (for row 0 3 (set (at relative row) (* angle (at axis row))))
      (axis_angle relative extra)
      (matmul3 (+ world joint9) extra driven))
    (for row 0 3
      (var i64 target (+ (* joint 12) (* row 4)))
      (for col 0 3
        (set (at affine (+ target col))
          (select (gt route 0) (at driven (+ (* row 3) col))
                  (at world (+ joint9 (* row 3) col)))))
      (set (at affine (+ target 3))
        (- (at positions (+ joint3 row)) (dot3 (+ affine target) (+ joints joint3)))))))

(export void gnm_cpu_add_basis ((i64 width) (i64 count) (in32 coefficients) (in32 basis)
                               (out32 vertices) (out64 sum))
  (for i 0 width (set (at sum i) (at vertices i)))
  (for row 0 count
    (var f64 weight (at coefficients row))
    (when (ne weight 0.0)
      (for i 0 width
        (set (at sum i) (+ (at sum i) (* weight (at basis (+ (* row width) i))))))))
  (for i 0 width (set (at vertices i) (at sum i))))

(export void gnm_cpu_mass ((i64 count) (index starts) (in32 weights) (out64 mass))
  (for vertex 0 count
    (var f64 weight 0.0)
    (for edge (at starts vertex) (at starts (+ vertex 1))
      (set weight (+ weight (at weights edge))))
    (set (at mass vertex) weight)))

(export void gnm_cpu_translate ((i64 count) (in32 displacement) (in64 mass) (out32 positions))
  (for vertex 0 count
    (for axis 0 3
      (var i64 index (+ (* vertex 3) axis))
      (var f32 translated (+ (at positions index) (at displacement axis)))
      (set (at positions index) (* translated (at mass vertex))))))

(export void gnm_cpu_skin ((i64 count) (in32 vertices) (in64 affine) (index starts)
                         (index joints) (in32 weights) (out32 out))
  (for vertex 0 count
    (array f64 sum 3)
    (var f64 x (at vertices (* vertex 3)))
    (var f64 y (at vertices (+ (* vertex 3) 1)))
    (var f64 z (at vertices (+ (* vertex 3) 2)))
    (for axis 0 3 (set (at sum axis) 0.0))
    (for edge (at starts vertex) (at starts (+ vertex 1))
      (for axis 0 3
        (var i64 a (+ (* (at joints edge) 12) (* axis 4)))
        (var f64 value (+ (* (at affine a) x) (* (at affine (+ a 1)) y)
                          (* (at affine (+ a 2)) z) (at affine (+ a 3))))
        (set (at sum axis) (+ (at sum axis) (* (at weights edge) value)))))
    (for axis 0 3 (set (at out (+ (* vertex 3) axis)) (at sum axis)))))
