FeatureScript 3083;
import(path : "onshape/std/common.fs", version : "3083.0");

// L-shaped bracket whose sketch carries its own constraints and dimensions (the way an export from another
// CAD program writes them): separate segments joined by coincident constraints, dimensions driven by variables.
export function build(context is Context, id is Id)
{
    variable(context, "width", 60 * millimeter);
    variable(context, "height", 40 * millimeter);
    variable(context, "wall", 8 * millimeter);
    variable(context, "holeDiameter", 6 * millimeter);
    variable(context, "thickness", 10 * millimeter);

    var sk = newSketch(context, id + "Profile", { "sketchPlane" : qCreatedBy(makeId("Top"), EntityType.FACE) });
    skLineSegment(sk, "l1", { "start" : vector(0, 0) * millimeter, "end" : vector(60, 0) * millimeter });
    skLineSegment(sk, "l2", { "start" : vector(60, 0) * millimeter, "end" : vector(60, 8) * millimeter });
    skLineSegment(sk, "l3", { "start" : vector(60, 8) * millimeter, "end" : vector(8, 8) * millimeter });
    skLineSegment(sk, "l4", { "start" : vector(8, 8) * millimeter, "end" : vector(8, 40) * millimeter });
    skLineSegment(sk, "l5", { "start" : vector(8, 40) * millimeter, "end" : vector(0, 40) * millimeter });
    skLineSegment(sk, "l6", { "start" : vector(0, 40) * millimeter, "end" : vector(0, 0) * millimeter });
    skCircle(sk, "c1", { "center" : vector(40, 4) * millimeter, "radius" : 3 * millimeter });
    skConstraint(sk, "k1", { "constraintType" : ConstraintType.COINCIDENT, "localFirst" : "l1.end", "localSecond" : "l2.start" });
    skConstraint(sk, "k2", { "constraintType" : ConstraintType.COINCIDENT, "localFirst" : "l2.end", "localSecond" : "l3.start" });
    skConstraint(sk, "k3", { "constraintType" : ConstraintType.COINCIDENT, "localFirst" : "l3.end", "localSecond" : "l4.start" });
    skConstraint(sk, "k4", { "constraintType" : ConstraintType.COINCIDENT, "localFirst" : "l4.end", "localSecond" : "l5.start" });
    skConstraint(sk, "k5", { "constraintType" : ConstraintType.COINCIDENT, "localFirst" : "l5.end", "localSecond" : "l6.start" });
    skConstraint(sk, "k6", { "constraintType" : ConstraintType.COINCIDENT, "localFirst" : "l6.end", "localSecond" : "l1.start" });
    skConstraint(sk, "k7", { "constraintType" : ConstraintType.COINCIDENT, "localFirst" : "l1.start",
            "externalSecond" : qCreatedBy(makeId("Origin"), EntityType.VERTEX) });
    skConstraint(sk, "h1", { "constraintType" : ConstraintType.HORIZONTAL, "localFirst" : "l1" });
    skConstraint(sk, "h2", { "constraintType" : ConstraintType.HORIZONTAL, "localFirst" : "l3" });
    skConstraint(sk, "h3", { "constraintType" : ConstraintType.HORIZONTAL, "localFirst" : "l5" });
    skConstraint(sk, "v1", { "constraintType" : ConstraintType.VERTICAL, "localFirst" : "l2" });
    skConstraint(sk, "v2", { "constraintType" : ConstraintType.VERTICAL, "localFirst" : "l4" });
    skConstraint(sk, "v3", { "constraintType" : ConstraintType.VERTICAL, "localFirst" : "l6" });
    skConstraint(sk, "d1", { "constraintType" : ConstraintType.LENGTH, "localFirst" : "l1", "length" : #width });
    skConstraint(sk, "d2", { "constraintType" : ConstraintType.LENGTH, "localFirst" : "l6", "length" : #height });
    skConstraint(sk, "d3", { "constraintType" : ConstraintType.DISTANCE, "localFirst" : "l1", "localSecond" : "l3", "length" : #wall });
    skConstraint(sk, "d4", { "constraintType" : ConstraintType.DISTANCE, "localFirst" : "l6", "localSecond" : "l4", "length" : #wall });
    skConstraint(sk, "d5", { "constraintType" : ConstraintType.DIAMETER, "localFirst" : "c1", "length" : #holeDiameter });
    skConstraint(sk, "d6", { "constraintType" : ConstraintType.DISTANCE, "localFirst" : "c1.center",
            "externalSecond" : qCreatedBy(makeId("Origin"), EntityType.VERTEX), "direction" : DimensionDirection.HORIZONTAL,
            "length" : #width - 20 * millimeter });
    skConstraint(sk, "m1", { "constraintType" : ConstraintType.DISTANCE, "localFirst" : "c1.center", "localSecond" : "l1",
            "length" : #wall / 2 });
    skSolve(sk);
    extrude(context, id + "Bracket", {
        "entities" : qSketchRegion(id + "Profile", true),
        "endBound" : BoundingType.BLIND,
        "depth" : #thickness });
}
