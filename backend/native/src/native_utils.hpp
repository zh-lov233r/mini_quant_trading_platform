#pragma once

#include <cstdint>
#include <string>
#include <string_view>

namespace quant_kernel {

std::string sha256_hex(std::string_view input);
std::string iso_date(std::int64_t ordinal);
void append_json_string(std::string& output, std::string_view value);
std::string json_string(std::string_view value);
void append_json_number(std::string& output, double value);

}  // namespace quant_kernel
