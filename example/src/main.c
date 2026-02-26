/*
 * Example embedded C application for demonstrating rvcov coverage.
 *
 * This is a bare-metal RISC-V program that exercises various code
 * paths including branches, loops, and function calls.
 */

#include <stdint.h>

/* Simple UART output (QEMU virt machine UART at 0x10000000) */
#define UART0_BASE 0x10000000
volatile uint8_t *uart = (volatile uint8_t *)UART0_BASE;

void uart_putc(char c) {
    *uart = c;
}

void uart_puts(const char *s) {
    while (*s) {
        uart_putc(*s++);
    }
}

/* ── Math utilities ─────────────────────────────────────────────── */

int abs_val(int x) {
    if (x < 0) {        /* branch: negative */
        return -x;
    } else {             /* branch: non-negative */
        return x;
    }
}

int clamp(int val, int lo, int hi) {
    if (val < lo) {      /* branch: below range */
        return lo;
    } else if (val > hi) { /* branch: above range */
        return hi;
    } else {              /* branch: in range */
        return val;
    }
}

int factorial(int n) {
    if (n <= 1) {        /* branch: base case */
        return 1;
    }
    int result = 1;
    for (int i = 2; i <= n; i++) {   /* loop branch */
        result *= i;
    }
    return result;
}

int fibonacci(int n) {
    if (n <= 0) return 0;  /* branch */
    if (n == 1) return 1;  /* branch */

    int a = 0, b = 1, temp;
    for (int i = 2; i <= n; i++) {  /* loop */
        temp = a + b;
        a = b;
        b = temp;
    }
    return b;
}

/* ── Classification function (multiple branches) ────────────────── */

const char* classify_number(int n) {
    if (n < 0) {
        return "negative";
    } else if (n == 0) {
        return "zero";
    } else if (n < 10) {
        return "small";
    } else if (n < 100) {
        return "medium";
    } else if (n < 1000) {
        return "large";
    } else {
        return "very large";
    }
}

/* ── Bit manipulation ───────────────────────────────────────────── */

int count_bits(uint32_t x) {
    int count = 0;
    while (x) {           /* loop branch */
        count += x & 1;
        x >>= 1;
    }
    return count;
}

int is_power_of_two(uint32_t x) {
    if (x == 0) {         /* branch */
        return 0;
    }
    return (x & (x - 1)) == 0;  /* expression */
}

/* ── Array operations ───────────────────────────────────────────── */

void bubble_sort(int arr[], int n) {
    for (int i = 0; i < n - 1; i++) {        /* outer loop */
        for (int j = 0; j < n - i - 1; j++) { /* inner loop */
            if (arr[j] > arr[j + 1]) {        /* swap branch */
                int temp = arr[j];
                arr[j] = arr[j + 1];
                arr[j + 1] = temp;
            }
        }
    }
}

int binary_search(int arr[], int n, int target) {
    int lo = 0, hi = n - 1;
    while (lo <= hi) {              /* loop branch */
        int mid = lo + (hi - lo) / 2;
        if (arr[mid] == target) {   /* found branch */
            return mid;
        } else if (arr[mid] < target) { /* search right */
            lo = mid + 1;
        } else {                     /* search left */
            hi = mid - 1;
        }
    }
    return -1;  /* not found */
}

/* ── Dead code (intentionally not called, to show uncovered) ───── */

int unused_function(int x) {
    return x * x + 2 * x + 1;
}

void another_unused(void) {
    int sum = 0;
    for (int i = 0; i < 100; i++) {
        sum += i;
    }
    /* This function is never called */
}

/* ── Main ───────────────────────────────────────────────────────── */

void _start(void) {
    uart_puts("rvcov demo: starting tests\n");

    /* Test abs_val */
    int a = abs_val(-42);
    int b = abs_val(17);
    uart_puts("abs_val: done\n");

    /* Test clamp */
    int c1 = clamp(5, 0, 10);   /* in range */
    int c2 = clamp(-5, 0, 10);  /* below */
    int c3 = clamp(15, 0, 10);  /* above */
    uart_puts("clamp: done\n");

    /* Test factorial */
    int f1 = factorial(1);  /* base case */
    int f2 = factorial(5);  /* iterative */
    uart_puts("factorial: done\n");

    /* Test fibonacci */
    int fib = fibonacci(10);
    uart_puts("fibonacci: done\n");

    /* Test classify_number - deliberately skip some branches */
    const char *cl1 = classify_number(-5);
    const char *cl2 = classify_number(0);
    const char *cl3 = classify_number(7);
    /* Note: "medium", "large", "very large" branches NOT tested */
    uart_puts("classify: done\n");

    /* Test bit operations */
    int bits = count_bits(0xDEADBEEF);
    int p2 = is_power_of_two(64);
    int np2 = is_power_of_two(65);
    int zp2 = is_power_of_two(0);
    uart_puts("bits: done\n");

    /* Test sort and search */
    int arr[] = {5, 3, 8, 1, 9, 2, 7};
    bubble_sort(arr, 7);

    int idx1 = binary_search(arr, 7, 5);  /* found */
    int idx2 = binary_search(arr, 7, 6);  /* not found */
    uart_puts("sort/search: done\n");

    uart_puts("All tests complete.\n");

    /* Exit QEMU */
    while (1) {
        asm volatile("wfi");
    }
}
