use std::collections::HashMap;

use opengrid_geom::Point3;

/// Uniform bucket grid over a point set for radius queries.
pub(crate) struct PointGrid<'a> {
    points: &'a [Point3],
    cell: f64,
    buckets: HashMap<[i64; 3], Vec<usize>>,
}

impl<'a> PointGrid<'a> {
    pub(crate) fn new(points: &'a [Point3], cell: f64) -> Self {
        let cell = if cell.is_finite() && cell > 0.0 {
            cell
        } else {
            1.0
        };
        let mut buckets = HashMap::<[i64; 3], Vec<usize>>::new();
        for (index, point) in points.iter().enumerate() {
            buckets
                .entry(Self::bucket(*point, cell))
                .or_default()
                .push(index);
        }
        Self {
            points,
            cell,
            buckets,
        }
    }

    fn bucket(point: Point3, cell: f64) -> [i64; 3] {
        [
            (point.x / cell).floor() as i64,
            (point.y / cell).floor() as i64,
            (point.z / cell).floor() as i64,
        ]
    }

    /// Indices within `radius` of `query`, nearest first (ties by index).
    pub(crate) fn within(&self, query: Point3, radius: f64) -> Vec<(usize, f64)> {
        let span = (radius / self.cell).ceil().max(1.0) as i64;
        let centre = Self::bucket(query, self.cell);
        let mut found = Vec::new();
        for dx in -span..=span {
            for dy in -span..=span {
                for dz in -span..=span {
                    let key = [centre[0] + dx, centre[1] + dy, centre[2] + dz];
                    for index in self.buckets.get(&key).into_iter().flatten() {
                        let distance = (self.points[*index] - query).norm();
                        if distance <= radius {
                            found.push((*index, distance));
                        }
                    }
                }
            }
        }
        found.sort_by(|left, right| left.1.total_cmp(&right.1).then(left.0.cmp(&right.0)));
        found
    }
}
