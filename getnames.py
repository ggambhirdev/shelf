import yaml

file_path = "companies.yaml"

try: 
    with open(file_path, "r") as file:
        companies_list = yaml.safe_load(file)
        print("--- Company Names ---")
        for company in companies_list:
            name = company.get('name')
            if name:
                print(name)
except FileNotFoundError:
    print(f"Error: The file '{file_path}' was not found.")
except yaml.YAMLError as exc:
    print(f"Error parsing YAML file: {exc}")