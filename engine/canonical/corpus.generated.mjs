export default [
  {
    "name": "one_point_zero",
    "source": "1.0",
    "expect": "1"
  },
  {
    "name": "negative_zero",
    "source": "-0",
    "expect": "0"
  },
  {
    "name": "positive_exponent_boundary",
    "source": "1e21",
    "expect": "1e+21"
  },
  {
    "name": "negative_exponent_boundary",
    "source": "1e-7",
    "expect": "1e-7"
  },
  {
    "name": "fixed_notation_boundary",
    "source": "1e-6",
    "expect": "0.000001"
  },
  {
    "name": "large_fixed_number",
    "source": "1e20",
    "expect": "100000000000000000000"
  },
  {
    "name": "oversized_integer_binary64",
    "source": "9007199254740993",
    "expect": "9007199254740992"
  },
  {
    "name": "utf16_surrogate_pair",
    "source": "{\"😀\":\"pair\",\"a\":\"😀\"}",
    "expect": "{\"a\":\"😀\",\"😀\":\"pair\"}"
  },
  {
    "name": "utf16_key_order",
    "source": "{\"דּ\":6,\"😀\":5,\"€\":4,\"ö\":3,\"1\":2,\"\\r\":1}",
    "expect": "{\"\\r\":1,\"1\":2,\"ö\":3,\"€\":4,\"😀\":5,\"דּ\":6}"
  },
  {
    "name": "chinese_key_order",
    "source": "{\"阿\":1,\"中\":2,\"a\":3,\"国\":4}",
    "expect": "{\"a\":3,\"中\":2,\"国\":4,\"阿\":1}"
  },
  {
    "name": "empty_object",
    "source": "{}",
    "expect": "{}"
  },
  {
    "name": "empty_array",
    "source": "[]",
    "expect": "[]"
  },
  {
    "name": "deep_nesting",
    "source": "{\"z\":[{\"z\":[{\"z\":[{\"z\":[{\"z\":[{\"z\":[{\"z\":[],\"a\":{}}],\"a\":{}}],\"a\":{}}],\"a\":{}}],\"a\":{}}],\"a\":{}}],\"a\":{}}",
    "expect": "{\"a\":{},\"z\":[{\"a\":{},\"z\":[{\"a\":{},\"z\":[{\"a\":{},\"z\":[{\"a\":{},\"z\":[{\"a\":{},\"z\":[{\"a\":{},\"z\":[]}]}]}]}]}]}]}"
  },
  {
    "name": "nan_rejected",
    "source": "NaN",
    "reject": true
  },
  {
    "name": "positive_infinity_rejected",
    "source": "Infinity",
    "reject": true
  },
  {
    "name": "negative_infinity_rejected",
    "source": "-Infinity",
    "reject": true
  },
  {
    "name": "overflow_to_infinity_rejected",
    "source": "1e400",
    "reject": true
  },
  {
    "name": "lone_surrogate_rejected",
    "source": "\"\\ud800\"",
    "reject": true
  }
]
