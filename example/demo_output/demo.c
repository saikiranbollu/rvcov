#include <stdint.h>

int abs_val(int x) {
    if (x < 0) {
        return -x;
    } else {
        return x;
    }
}

int clamp(int val, int lo, int hi) {
    if (val < lo) {
        return lo;
    } else if (val > hi) {
        return hi;
    } else {
        return val;
    }
}

int factorial(int n) {
    if (n <= 1) {
        return 1;
    }
    int result = 1;
    for (int i = 2; i <= n; i++) {
        result *= i;
    }
    return result;
}

const char* classify(int n) {
    if (n < 0) {
        return "negative";
    } else if (n == 0) {
        return "zero";
    } else if (n < 10) {
        return "small";
    } else if (n < 100) {
        return "medium";
    } else {
        return "large";
    }
}

/* This function is never called */
int unused_func(int x) {
    return x * x;
}

int main(void) {
    int a = abs_val(-5);
    int b = abs_val(10);
    int c = clamp(5, 0, 10);
    int d = clamp(-3, 0, 10);
    /* clamp above range NOT tested */
    int f = factorial(5);
    const char *cl = classify(-1);
    const char *c2 = classify(0);
    /* classify: small, medium, large NOT tested */
    return 0;
}
