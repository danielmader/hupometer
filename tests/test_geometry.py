import numpy as np

from verkehrszaehler.video.geometry import CountingLine, GroundPlane, to_pixels


def test_to_pixels():
    assert np.allclose(to_pixels([[0.5, 0.25]], 320, 240), [[160, 60]])


def test_crossing_directions_vertical_line():
    line = CountingLine(np.array([160.0, 0.0]), np.array([160.0, 240.0]))
    # links → rechts = Richtung 0
    assert line.crossing_direction(np.array([150.0, 100.0]), np.array([170.0, 100.0])) == 0
    assert line.crossing_direction(np.array([170.0, 100.0]), np.array([150.0, 100.0])) == 1
    # keine Kreuzung
    assert line.crossing_direction(np.array([100.0, 100.0]), np.array([150.0, 100.0])) is None
    # außerhalb der Strecke (unterhalb des Linienendes)
    short = CountingLine(np.array([160.0, 0.0]), np.array([160.0, 50.0]))
    assert short.crossing_direction(np.array([150.0, 100.0]), np.array([170.0, 100.0])) is None


def test_touching_line_counts_once():
    line = CountingLine(np.array([160.0, 0.0]), np.array([160.0, 240.0]))
    p = [np.array([150.0, 50.0]), np.array([160.0, 50.0]), np.array([170.0, 50.0])]
    results = [line.crossing_direction(p[0], p[1]), line.crossing_direction(p[1], p[2])]
    assert results.count(0) == 1


def test_homography_roundtrip_and_axis():
    img = np.array([[32, 120], [288, 120], [288, 216], [32, 216]], float)
    world = np.array([[0, 4], [20, 4], [20, 0], [0, 0]], float)
    gp = GroundPlane(img, world, [1, 0])
    assert np.allclose(gp.to_world(img), world, atol=1e-6)
    assert np.allclose(gp.to_image(world), img, atol=1e-6)
    s = gp.along_axis(np.array([[32, 216], [160, 216]], float))
    assert np.allclose(s, [0, 10])
    length = gp.extent_along_axis(np.array([[32.0, 200.0]]), np.array([[96.0, 200.0]]))
    assert np.allclose(length, 5.0)
