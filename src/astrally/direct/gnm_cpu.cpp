#include <cstdint>

extern "C" void gnm_skin_cpu(int vertices, const float positions[][3],
                            const double transforms[][3][4], const int32_t *starts,
                            const int32_t *joints, const float *weights, float out[][3]) {
    for (int vertex = 0; vertex < vertices; ++vertex) {
        const auto &[x, y, z] = positions[vertex];
        double sum[3]{};
        for (int i = starts[vertex]; i < starts[vertex + 1]; ++i) {
            const auto &matrix = transforms[joints[i]];
            for (int axis = 0; axis < 3; ++axis) {
                const auto &[a, b, c, t] = matrix[axis];
                sum[axis] += weights[i] * (a * x + b * y + c * z + t);
            }
        }
        for (int axis = 0; axis < 3; ++axis) out[vertex][axis] = float(sum[axis]);
    }
}
