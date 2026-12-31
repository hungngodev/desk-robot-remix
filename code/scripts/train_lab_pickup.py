"""Rebuild lab_pickup.json on stdout using only synthetic onboard views."""

import json
import random

import cv2
import numpy as np
from desk_robot.desk_lab import LabDesk, pickup_features
from desk_robot.virtual_desk import DeskObject, DeskObstacle, HonestDeskVision

PALETTE = ((235, 25, 25), (25, 55, 235), (25, 185, 30), (240, 210, 25))


def examples():
    for seed in (80211, 80212):
        rng = random.Random(seed)
        for i in range(512):
            occluded = seed == 80212
            dx = rng.uniform(70, 120) if occluded else rng.uniform(55, 115 if i % 2 else 250)
            dy = rng.uniform(-0.3, 0.3) * dx
            yaw = rng.randint(-3141, 3141)
            post = None
            if occluded:
                post = DeskObstacle(
                    "post", 355 + rng.uniform(0, 6), 300 + rng.uniform(-24, 24),
                    rng.uniform(1, 6), rng.uniform(4, 20),
                )
            for kind in ("key", "candy", "block", "tape"):
                desk = LabDesk()
                obj = DeskObject("object", desk.x_mm + dx, desk.y_mm + dy, rng.choice(PALETTE),
                                 kind, yaw_mrad=yaw)
                desk.objects = {obj.name: obj}
                if post:
                    desk.add_obstacle(post)
                try:
                    jpeg = desk.render_pet_camera()
                finally:
                    desk.release_camera()
                for _, _, box in HonestDeskVision._blobs(jpeg):
                    yield kind, pickup_features(jpeg, box)


def train():
    labels, samples = zip(*examples(), strict=True)
    vectors = np.stack(samples)
    result = {}
    for kind in ("key", "candy"):
        truth = (np.asarray(labels) == kind).astype(np.int32)
        svm = cv2.ml.SVM_create()
        svm.setType(cv2.ml.SVM_C_SVC)
        svm.setKernel(cv2.ml.SVM_LINEAR)
        svm.train(vectors, cv2.ml.ROW_SAMPLE, truth)
        # OpenCV's positive margin represents class 0. Export the class 1 score.
        bias = svm.getDecisionFunction(0)[0]
        weights = -svm.getSupportVectors()[0]
        if not np.array_equal(vectors @ weights + bias > 0, svm.predict(vectors)[1].ravel()):
            raise ValueError(f"Export disagrees with the trained {kind} classifier")
        result[kind] = [bias, *weights.tolist()]
    return result


if __name__ == "__main__":
    print(json.dumps(train(), allow_nan=False, separators=(",", ":")))
